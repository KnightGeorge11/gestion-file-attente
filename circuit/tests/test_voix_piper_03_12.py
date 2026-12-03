"""
Voix des annonces (03/12/2026) : la voix pico n'était pas claire. Piper (voix
« siwis ») la remplace : « Ticket, M 1, salle 2 », articulé, 14 % plus lent.
"""

import tempfile
import wave
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings

from circuit import annonce_vocale
from circuit.annonce_vocale import MODELE_PIPER, fichier_annonce, voix_piper


def duree(fichier):
    with wave.open(str(fichier)) as son:
        return son.getnframes() / son.getframerate()


class VoixPiperTests(SimpleTestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.reglage = override_settings(MEDIA_ROOT=self.media, ANNONCE_VOCALE_SERVEUR=True)
        self.reglage.enable()
        annonce_vocale.voix_disponible.cache_clear()

    def tearDown(self):
        self.reglage.disable()
        annonce_vocale.voix_disponible.cache_clear()

    def test_la_voix_est_livree_avec_le_projet(self):
        self.assertTrue(MODELE_PIPER.exists())
        self.assertTrue(Path(f"{MODELE_PIPER}.json").exists())
        self.assertIsNotNone(voix_piper())

    def test_annonce_avec_des_pauses(self):
        fichier = fichier_annonce("Ticket, M 1, Salle 2")
        self.assertTrue(fichier.name.startswith("piper-"))     # jamais l'ancien fichier pico du cache
        sans_pause = fichier_annonce("Ticket M 1 Salle 2")
        self.assertGreater(duree(fichier), duree(sans_pause) + 0.3)   # les virgules font des respirations
        self.assertEqual(fichier_annonce("Ticket, M 1, Salle 2"), fichier)   # gardé en cache

    def test_format_ticket_numero_salle(self):
        appel = type("A", (), {"numero_ticket": "M001", "nom_service": "Médecin", "poste": "2"})()
        self.assertEqual(annonce_vocale.texte_annonce(appel), "Ticket, M 1, Salle 2")
        appel = type("A", (), {"numero_ticket": "P012", "nom_service": "Pharmacie", "poste": ""})()
        self.assertEqual(annonce_vocale.texte_annonce(appel), "Ticket, P 12, Pharmacie")

    def test_sans_piper_l_ancienne_voix_reste(self):
        with mock.patch.object(annonce_vocale, "voix_piper", return_value=None), \
                mock.patch.object(annonce_vocale, "_commande", return_value=None):
            self.assertIsNone(fichier_annonce("Ticket, D 3, Dentiste"))
