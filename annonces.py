#!/usr/bin/env python3
"""Génère des annonces Leboncoin / Vinted à partir de modeles.json."""
import argparse
import json
import random
import re
import sys
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from curl_cffi import requests

CLES = {"nom", "lien_modele_3d", "prix_vente_euros", "matiere", "description"}
SUFFIXE = " - impression 3D"
RE_IMAGES = re.compile(
    r'https://makerworld\.bblmw\.com/makerworld/model/[^"\s\\]+\.(?:jpe?g|png|webp)'
)
RE_NON_MOT = re.compile(r"\W+")
MAX_IMAGES = 5


# ---------- Texte ----------

def tronquer(texte, n):
    return texte if len(texte) <= n else texte[: n - 1].rstrip() + "…"


def titre(nom, limite):
    return nom + SUFFIXE if len(nom) + len(SUFFIXE) <= limite else tronquer(nom, limite)


def prix(p):
    return f"{p:g}".replace(".", ",")


def slug(nom):
    ascii_ = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode()
    return RE_NON_MOT.sub("-", ascii_.lower()).strip("-")[:40]


def leboncoin(p):
    # Titre 70 caractères max, pas de lien externe dans le texte
    corps = f"""{p['description']}

• Matière : {p['matiere']}
• Impression 3D fabriquée sur commande
• Neuf, fait main (imprimante 3D FDM)
• Couleur au choix, me demander les coloris disponibles

Remise en main propre ou envoi possible (frais de port en plus).
Besoin d'un support 10 pouces sur-mesure pour un autre équipement (TP-Link Omada, Beelink, Minisforum, switch Netgear, panneau Keystone 12 ports, oreilles de rack...) ? Contactez-moi par message !
"""
    return titre(p["nom"], 70), corps


def vinted(p):
    tag = RE_NON_MOT.sub("", p["matiere"].lower())
    corps = f"""{p['description']}

Matière : {p['matiere']}
Imprimé en 3D 🖨️ sur commande
Neuf, jamais utilisé. Couleur au choix, demandez-moi !

Envoi soigné, lot possible pour économiser les frais de port.

#impression3d #3dprint #{tag} #fait_main #homelab"""
    return titre(p["nom"], 60), corps


PLATEFORMES = {"leboncoin": leboncoin, "vinted": vinted}


def ecrire(chemin, t, p, corps):
    # SOURCE = pour toi (licence), à ne pas recopier dans l'annonce
    chemin.write_text(
        f"TITRE : {t}\nPRIX : {prix(p['prix_vente_euros'])} €\n"
        f"SOURCE (ne pas copier) : {p['lien_modele_3d']}\n\n{corps}\n",
        encoding="utf-8",
    )


# ---------- Réseau ----------

def scraper_images(data, chemin_json, session, force=False):
    """Complète item['images'] (sauter ceux déjà faits sauf force) et sauvegarde."""
    a_faire = [it for it in data if force or not it.get("images")]
    for i, item in enumerate(a_faire):
        try:
            resp = session.get(item["lien_modele_3d"], timeout=20)
            if resp.status_code == 200:
                item["images"] = list(dict.fromkeys(RE_IMAGES.findall(resp.text)))[:MAX_IMAGES]
                print(f"OK ({len(item['images'])} imgs) : {item['nom']}")
            else:
                print(f"HTTP {resp.status_code} : {item['lien_modele_3d']}", file=sys.stderr)
        except Exception as e:
            print(f"Erreur sur {item['lien_modele_3d']} : {e}", file=sys.stderr)
        if i < len(a_faire) - 1:
            time.sleep(random.uniform(1.5, 3.5))

    # Écriture atomique : pas de JSON corrompu si on interrompt
    tmp = chemin_json.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(chemin_json)


def telecharger_image(session, url, cible):
    if cible.exists() and cible.stat().st_size > 0:
        return True
    try:
        r = session.get(url, timeout=30)
        r.raise_for_status()
        cible.write_bytes(r.content)
        return True
    except Exception as e:
        print(f"  ✗ {cible.name} : {e}", file=sys.stderr)
        return False


def telecharger_images(session, urls, dossier, pool):
    dossier.mkdir(exist_ok=True)
    cibles = [
        dossier / f"{n:02d}{Path(urlparse(u).path).suffix or '.jpg'}"
        for n, u in enumerate(urls, 1)
    ]
    return sum(pool.map(lambda uc: telecharger_image(session, *uc), zip(urls, cibles)))


# ---------- Génération ----------

def generer(produits, racine, session):
    racine.mkdir(exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, p in enumerate(produits, 1):
            manque = sorted(CLES - p.keys())
            if manque:
                print(f"✗ entrée {i} : clés manquantes {manque}", file=sys.stderr)
                continue
            dossier = racine / f"{i:02d}_{slug(p['nom'])}"
            dossier.mkdir(exist_ok=True)
            for nom_pf, fabrique in PLATEFORMES.items():
                t, corps = fabrique(p)
                ecrire(dossier / f"{nom_pf}.txt", t, p, corps)
            urls = p.get("images", [])
            ok = telecharger_images(session, urls, dossier / "images", pool)
            print(f"✓ {p['nom']} ({ok}/{len(urls)} images)")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", type=Path, default=Path("modeles.json"))
    ap.add_argument("--sortie", type=Path, default=Path("annonces"))
    ap.add_argument("--no-scrape", action="store_true", help="ne pas rechercher d'images")
    ap.add_argument("--force", action="store_true", help="re-scraper même si images déjà présentes")
    args = ap.parse_args()

    data = json.loads(args.json.read_text(encoding="utf-8"))
    session = requests.Session(impersonate="chrome")

    if not args.no_scrape:
        scraper_images(data, args.json, session, args.force)
    generer(data, args.sortie, session)
    print(f"\nAnnonces dans ./{args.sortie}/")


if __name__ == "__main__":
    main()