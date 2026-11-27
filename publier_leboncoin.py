
import argparse
import configparser
import json
import random
import re
import shutil
import tempfile
import time
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.firefox.options import Options

URL_DEPOT = "https://www.leboncoin.fr/deposer-une-annonce"
ETAT = Path("publiees.json")  # dossiers déjà traités
EXTS = {".jpg", ".jpeg", ".png", ".webp"}
MINUS = "translate({0}, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')"


# ---------- Profil Firefox ----------

def trouver_profil() -> Path:
    for base in (Path.home() / ".config/mozilla/firefox", Path.home() / ".mozilla/firefox"):
        ini = base / "profiles.ini"
        if not ini.exists():
            continue
        cp = configparser.ConfigParser()
        cp.read(ini)
        # Firefox récent : section [Install...] avec Default=<chemin>
        for s in cp.sections():
            if s.startswith("Install") and cp[s].get("Default"):
                return base / cp[s]["Default"]
        for s in cp.sections():
            if s.startswith("Profile") and cp[s].get("Default") == "1":
                p = cp[s]["Path"]
                return base / p if cp[s].get("IsRelative") == "1" else Path(p)
    raise FileNotFoundError("profil Firefox introuvable")


def copie_profil() -> Path:
    src = trouver_profil()
    dst = Path(tempfile.mkdtemp(prefix="ff_")) / "profil"
    shutil.copytree(
        src, dst, ignore_dangling_symlinks=True,
        ignore=shutil.ignore_patterns("lock", ".parentlock", "parent.lock", "cache2", "storage"),
    )
    print(f"Profil copié : {src.name} → {dst}")
    return dst


def lancer_firefox():
    opts = Options()
    opts.add_argument("-profile")
    opts.add_argument(str(copie_profil()))
    opts.binary_location = shutil.which("firefox") or "/usr/bin/firefox"
    return webdriver.Firefox(options=opts)


# ---------- Annonces ----------

def lire_annonce(dossier: Path):
    txt = (dossier / "leboncoin.txt").read_text(encoding="utf-8")
    titre = re.search(r"^TITRE : (.+)$", txt, re.M).group(1)
    prix = re.search(r"^PRIX : ([\d,]+)", txt, re.M).group(1).split(",")[0]
    corps = txt.split("\n\n", 1)[1].strip()  # après l'en-tête (la SOURCE n'est jamais publiée)
    photos = sorted(p for p in (dossier / "images").glob("*") if p.suffix.lower() in EXTS)
    return titre, prix, corps, [str(p.resolve()) for p in photos[:10]]


# ---------- Remplissage ----------

def essayer(nom, action):
    """Le DOM de Leboncoin change souvent : en cas d'échec, l'humain remplit."""
    try:
        action()
        print(f"  ✓ {nom}")
    except Exception as e:
        print(f"  ⚠ {nom} à remplir à la main ({type(e).__name__})")


def champ(driver, mots):
    """Trouve un input/textarea via son label, son placeholder ou son name."""
    for m in mots:
        xpaths = (
            f"//label[contains({MINUS.format('.')}, '{m}')]/following::*[self::input or self::textarea][1]",
            f"//*[(self::input or self::textarea) and contains({MINUS.format('@placeholder')}, '{m}')]",
            f"//*[(self::input or self::textarea) and contains(@name, '{m}')]",
        )
        for xp in xpaths:
            els = driver.find_elements(By.XPATH, xp)
            if els:
                return els[0]
    raise LookupError(mots)


def visible(driver, mots=None, css=None):
    """Retourne l'élément s'il est présent ET affiché, sinon None (jamais d'exception)."""
    try:
        el = driver.find_element(By.CSS_SELECTOR, css) if css else champ(driver, mots)
        return el if (css or el.is_displayed()) else None
    except Exception:
        return None


def attendre(test, message, timeout=600):
    """Attend (sans bloquer sur un clic) que `test()` renvoie quelque chose de vrai.
    Au bout du timeout, laisse l'humain débloquer avec Entrée."""
    fin = time.time() + timeout
    while time.time() < fin:
        res = test()
        if res:
            return res
        time.sleep(0.5)
    input(f"  ⚠ {message} — fais-le à la main puis Entrée… ")
    return test()


MOTS_TITRE = ["titre", "subject"]
MOTS_DESC = ["description", "body"]
MOTS_PRIX = ["prix", "price"]


def remplir(driver, titre, prix, corps, photos):
    driver.get(URL_DEPOT)

    # Étape 1 : titre + catégorie (la catégorie et « Continuer » sont à toi)
    el = attendre(lambda: visible(driver, MOTS_TITRE), "champ titre introuvable")
    essayer("titre", lambda: el.send_keys(titre))
    print("  … choisis la catégorie puis clique sur Continuer")

    # Étape 2 : photos (on attend que l'étape 1 ait disparu pour ne pas uploader trop tôt)
    attendre(lambda: not visible(driver, MOTS_TITRE) and visible(driver, css="input[type=file]") is None
             or visible(driver, css="input[type=file]"),
             "étape photos non atteinte")
    if photos:
        essayer("photos", lambda: driver.find_element(By.CSS_SELECTOR, "input[type=file]")
                .send_keys("\n".join(photos)))
    print("  … vérifie les photos puis clique sur Continuer")

    # Étape 3 : description + prix
    el = attendre(lambda: visible(driver, MOTS_DESC), "champ description introuvable")
    essayer("description", lambda: el.send_keys(corps))
    essayer("prix", lambda: champ(driver, MOTS_PRIX).send_keys(prix))


# ---------- Main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dossier", type=Path, default=Path("annonces"))
    ap.add_argument("--max", type=int, default=50, help="annonces par session")
    args = ap.parse_args()

    faites = set(json.loads(ETAT.read_text())) if ETAT.exists() else set()
    a_traiter = [d for d in sorted(args.dossier.iterdir())
                 if (d / "leboncoin.txt").exists() and d.name not in faites][: args.max]
    if not a_traiter:
        print("Rien à publier.")
        return

    driver = lancer_firefox()
    try:
        driver.get("https://www.leboncoin.fr/")
        for d in a_traiter:
            titre, prix, corps, photos = lire_annonce(d)
            print(f"\n→ {d.name} : {titre} ({prix} €, {len(photos)} photos)")
            remplir(driver, titre, prix, corps, photos)
            rep = input("Complète catégorie/localisation et PUBLIE. "
                        "Entrée = publiée, s = passer, q = quitter : ").strip().lower()
            if rep == "q":
                break
            if rep != "s":
                faites.add(d.name)
                ETAT.write_text(json.dumps(sorted(faites), indent=2))
                time.sleep(random.uniform(20, 45))  # rythme humain
    finally:
        driver.quit()


if __name__ == "__main__":
    main()