"""
Test d'une journée simultanée (04/12/2026) : la borne et la prise en charge
au dentiste (quota) verrouillaient aussi la ligne du centre, à cause du tri
par défaut des bornes et des parcours (« centre » en premier). Un agent qui
enregistrait une action dans le même centre attendait alors la borne, qui
attendait sa file : interblocage, erreur 500 à la borne ou sur « Appeler ».

Règle vérifiée ici : aucun « FOR UPDATE » ne doit prendre la ligne du centre.
"""

import re

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from centres.models import Borne
from circuit import services

from .base import LUNDI_MATIN, a_heure, activer_borne
from .test_vues import BaseVues


def verrous_sur_le_centre(requetes):
    """Requêtes « FOR UPDATE » qui joignent la table des centres sans se limiter à leur propre ligne."""
    fautives = []
    for q in requetes:
        sql = q["sql"]
        if not re.search(r"FOR (NO KEY )?UPDATE", sql):
            continue
        if '"centres_centre"' in sql and not re.search(r"FOR (NO KEY )?UPDATE OF", sql):
            fautives.append(sql)
        elif re.search(r'FOR (NO KEY )?UPDATE OF [^;]*"centres_centre"', sql):
            fautives.append(sql)
    return fautives


@override_settings(RESEAU_LOCAL_UNIQUEMENT=True, BORNE_DELAI_MIN_SECONDES=0)
class VerrousSansLigneDuCentreTests(BaseVues):
    def test_la_borne_ne_verrouille_pas_le_centre(self):
        borne = Borne(centre=self.d.centre, code="B1", libelle="Borne entrée")
        borne.generer_cle()
        borne.save()
        activer_borne(self.client, borne)
        with CaptureQueriesContext(connection) as requetes:
            reponse = self.client.post(reverse("circuit:borne_emettre"),
                                       {"mode": "INTERNE", "parcours": self.d.parcours["E"].pk})
        self.assertEqual(reponse.status_code, 302)
        self.assertTrue(any("FOR UPDATE" in q["sql"] and '"centres_borne"' in q["sql"] for q in requetes),
                        "la borne doit toujours verrouiller sa propre ligne")
        self.assertEqual(verrous_sur_le_centre(requetes), [])

    def test_prise_en_charge_au_dentiste_ne_verrouille_pas_le_centre(self):
        dentiste = self.d.agent("den1", "Dentiste", ["DEN"])
        with a_heure(LUNDI_MATIN):
            ticket = self.d.ticket("D")
            entree = self.d.entree(ticket)
            services.appeler(self.d.file("ACC"), self.accueil)
            services.prendre_en_charge(entree, self.accueil)
            services.terminer(entree, self.accueil)
            entree = self.d.entree(ticket)
            self.assertEqual(entree.file.service.code, "DEN")
            services.appeler(self.d.file("DEN"), dentiste)
            with CaptureQueriesContext(connection) as requetes:
                services.prendre_en_charge(entree, dentiste)
        self.assertTrue(any("FOR UPDATE" in q["sql"] and '"parcours_parcours"' in q["sql"] for q in requetes),
                        "la prise en charge doit toujours verrouiller le parcours soumis au quota")
        self.assertEqual(verrous_sur_le_centre(requetes), [])
