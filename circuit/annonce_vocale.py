"""
Annonce vocale des appels, fabriquée par le serveur (décision du 21/11/2026).

Les navigateurs des TV Android (TV Bro, Puffin TV… : moteur WebView) n'ont
pas de synthèse vocale : la voix ne peut pas venir de la TV. Le serveur
fabrique donc un fichier audio (« Ticket, M 1, Salle 2 ») avec
une voix française installée sur la machine, sans Internet, et l'écran le
joue. Les fichiers sont gardés en cache (un par texte).

Voix utilisée (décision du 03/12/2026 : la voix pico n'était pas claire) :
- d'abord Piper, voix française « siwis » (circuit/voix/), plus naturelle,
  14 % plus lente que sa vitesse normale, articulée, la phrase dite d'un trait ;
- à défaut, selon le système : Windows (Microsoft Hortense, par System.Speech),
  Ubuntu (pico2wave, sinon espeak-ng).

Le texte vient toujours de l'appel enregistré (numéro, service, poste) :
jamais d'un texte envoyé par le navigateur.
"""

import hashlib
import logging
import os
import platform
import shutil
import subprocess
import tempfile
import wave
from functools import lru_cache
from pathlib import Path

from django.conf import settings

journal = logging.getLogger(__name__)

DELAI_SECONDES = 20

# Voix Piper (licence CC-BY 4.0, voir circuit/voix/LISEZMOI.md), réglée à
# l'écoute le 03/12/2026 : « Ticket, M 1, salle 2 » dit d'un trait, articulé.
MODELE_PIPER = Path(__file__).resolve().parent / "voix" / "fr_FR-siwis-medium.onnx"
LENTEUR = 1.14        # 14 % plus lent que la vitesse normale de la voix
ARTICULATION = 0.35   # moins de variation du timbre (défaut de la voix : 0,667)
REGULARITE = 0.4      # durée des sons plus régulière (défaut de la voix : 0,8)

SCRIPT_WINDOWS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voix = New-Object System.Speech.Synthesis.SpeechSynthesizer
$francaise = $voix.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'fr*' } | Select-Object -First 1
if ($null -eq $francaise) { exit 3 }
if ($env:ANNONCE_FICHIER -eq '') { exit 0 }
$voix.SelectVoice($francaise.VoiceInfo.Name)
$voix.Rate = -1
$voix.SetOutputToWaveFile($env:ANNONCE_FICHIER)
$voix.Speak($env:ANNONCE_TEXTE)
$voix.Dispose()
"""


def numero_parle(numero):
    """
    « M001 » → « Ticket M 1 » (décision du 01/12/2026, remplace « M 0 0 1 ») :
    le mot « ticket », la lettre, puis le nombre sans les zéros de tête.
    """
    lettres = "".join(c for c in numero if not c.isdigit()).strip()
    chiffres = "".join(c for c in numero if c.isdigit())
    nombre = str(int(chiffres)) if chiffres else ""
    return " ".join(morceau for morceau in ("Ticket", lettres, nombre) if morceau)


def texte_annonce(appel):
    """
    « Ticket, M 1, Salle 2 » (décision du 03/12/2026) : le mot « ticket », le
    numéro, puis la salle (ou le guichet). Sans salle, le service : « Ticket, P 1, Pharmacie ».
    Chaque virgule devient une courte pause dans la voix.
    """
    from comptes.models import salle_lisible

    numero = numero_parle(appel.numero_ticket).removeprefix("Ticket").strip()
    lieu = salle_lisible(appel.poste) if appel.poste else appel.nom_service
    return ", ".join(morceau for morceau in ("Ticket", numero, lieu) if morceau)


def _commande(fichier, texte):
    """Commande de synthèse du système, ou None si aucune voix française n'est disponible."""
    if platform.system() == "Windows":
        powershell = shutil.which("powershell") or shutil.which("powershell.exe")
        if powershell:
            return [powershell, "-NoProfile", "-NonInteractive", "-Command", SCRIPT_WINDOWS]
        return None
    if shutil.which("pico2wave"):
        return ["pico2wave", "-l", "fr-FR", "-w", str(fichier), texte]
    if shutil.which("espeak-ng"):
        return ["espeak-ng", "-v", "fr", "-s", "150", "-w", str(fichier), texte]
    return None


def _executer(commande, fichier, texte):
    environnement = {**os.environ, "ANNONCE_FICHIER": str(fichier), "ANNONCE_TEXTE": texte}
    resultat = subprocess.run(   # noqa: S603 - commande fixe, texte passé hors de la ligne de commande sous Windows
        commande, env=environnement, capture_output=True, timeout=DELAI_SECONDES, check=False,
    )
    return resultat.returncode


@lru_cache(maxsize=1)
def voix_piper():
    """Voix Piper chargée une fois par processus, ou None (module ou fichier absent)."""
    if not MODELE_PIPER.exists():
        return None
    try:
        from piper import PiperVoice

        return PiperVoice.load(MODELE_PIPER)
    except Exception as erreur:  # noqa: BLE001 - toute panne de Piper : on garde l'ancienne voix
        journal.warning("Voix Piper indisponible : %s", erreur)
        return None


def _fabriquer_piper(voix, fichier, texte):
    """« Ticket, M 1, salle 2. » : une seule phrase, les virgules font de courtes respirations."""
    from piper import SynthesisConfig

    reglage = SynthesisConfig(length_scale=LENTEUR, noise_scale=ARTICULATION, noise_w_scale=REGULARITE)
    with wave.open(str(fichier), "wb") as sortie:
        voix.synthesize_wav(texte.rstrip(".") + ".", sortie, syn_config=reglage)


@lru_cache(maxsize=1)
def voix_disponible():
    """Vrai si le serveur sait fabriquer une annonce en français."""
    if not getattr(settings, "ANNONCE_VOCALE_SERVEUR", True):
        return False
    if voix_piper() is not None:
        return True
    commande = _commande(Path("essai.wav"), "essai")
    if commande is None:
        return False
    if platform.system() != "Windows":
        return True
    try:
        return _executer(commande, "", "") == 0   # fichier vide : vérifie seulement la voix
    except (OSError, subprocess.SubprocessError):
        return False


def dossier_annonces():
    dossier = Path(settings.MEDIA_ROOT) / "annonces"
    dossier.mkdir(parents=True, exist_ok=True)
    return dossier


def fichier_annonce(texte):
    """
    Chemin du fichier WAV de ce texte (fabriqué au premier besoin), ou None si
    la synthèse est impossible.
    """
    empreinte = hashlib.sha256(texte.encode("utf-8")).hexdigest()[:32]
    # Nom propre à la voix Piper : les annonces déjà fabriquées avec l'ancienne
    # voix (gardées sur le serveur) ne sont plus rejouées.
    voix = voix_piper() if getattr(settings, "ANNONCE_VOCALE_SERVEUR", True) else None
    fichier = dossier_annonces() / (f"piper-{empreinte}.wav" if voix else f"{empreinte}.wav")
    if fichier.exists() and fichier.stat().st_size > 0:
        return fichier
    if not voix_disponible():
        return None
    # Fabriqué dans un fichier temporaire puis renommé : deux écrans qui
    # demandent la même annonce en même temps ne lisent jamais un fichier à moitié écrit.
    descripteur, temporaire = tempfile.mkstemp(suffix=".wav", dir=dossier_annonces())
    os.close(descripteur)
    try:
        if voix is not None:
            _fabriquer_piper(voix, temporaire, texte)
            commande, retour = None, 0
        else:
            commande = _commande(Path(temporaire), texte)
            retour = None if commande is None else _executer(commande, temporaire, texte)
        if (voix is None and commande is None) or retour != 0 or os.path.getsize(temporaire) == 0:
            journal.warning("Annonce vocale impossible pour « %s ».", texte)
            return None
        os.replace(temporaire, fichier)
        return fichier
    except (OSError, subprocess.SubprocessError) as erreur:
        journal.warning("Annonce vocale impossible pour « %s » : %s", texte, erreur)
        return None
    finally:
        if os.path.exists(temporaire):
            os.remove(temporaire)
