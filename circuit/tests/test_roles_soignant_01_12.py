"""
01/12/2026 : rôles simplifiés. Infirmerie, Dentiste et Échographie deviennent
« Soignant » (le service coché dit où il travaille) ; le type de compte est
remplacé par une case « Administrateur de la plateforme ».
"""

import importlib

from django.apps import apps
from django.contrib.auth.models import Group
from django.urls import reverse

from comptes.models import AffectationService, AffectationUtilisateur, Utilisateur
from comptes.permissions import a_droit
from comptes.presence import est_relais_possible

from .test_vues import BaseVues


class RolesSoignantTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.admin_c = self.d.agent("admin_c", "Administrateur de centre")
        self.connecter(self.admin_c, self.d.centre)

    def creer(self, role, *codes, nom="Rakoto"):
        return self.client.post(reverse("comptes:nouveau"), {
            "prenom": "Jean", "nom": nom, "role": Group.objects.get(name=role).pk,
            "services": [self.d.svc[c].pk for c in codes],
        }, follow=True)

    def test_soignant_propose_anciens_roles_caches(self):
        page = self.client.get(reverse("comptes:nouveau")).content.decode()
        self.assertIn(">Soignant<", page)
        for ancien in ("Infirmerie", "Dentiste", "Échographie"):
            self.assertNotIn(f">{ancien}</option>", page)

    def test_soignant_doit_choisir_son_service(self):
        reponse = self.creer("Soignant")
        self.assertContains(reponse, "Choisissez le service")
        self.assertFalse(Utilisateur.objects.filter(last_name="Rakoto").exists())

    def test_soignant_dentiste_travaille_au_dentiste_seulement(self):
        self.creer("Soignant", "DEN")
        compte = Utilisateur.objects.get(last_name="Rakoto")
        self.assertEqual(compte.type_compte, Utilisateur.TypeCompte.AGENT)
        self.assertTrue(a_droit(compte, "circuit.appeler", self.d.centre, self.d.svc["DEN"]))
        self.assertFalse(a_droit(compte, "circuit.appeler", self.d.centre, self.d.svc["MED"]))

    def test_relais_de_l_accueil_seulement_pour_l_infirmerie(self):
        self.creer("Soignant", "INF", nom="Infirmier")
        self.creer("Soignant", "DEN", nom="Dentiste")
        infirmier = AffectationUtilisateur.objects.get(utilisateur__last_name="Infirmier")
        dentiste = AffectationUtilisateur.objects.get(utilisateur__last_name="Dentiste")
        self.assertTrue(est_relais_possible(infirmier))
        self.assertFalse(est_relais_possible(dentiste))
        # Sans agent d'accueil connecté, l'infirmier soignant appelle à l'accueil ; le dentiste non.
        self.assertTrue(a_droit(infirmier.utilisateur, "circuit.appeler", self.d.centre, self.d.svc["ACC"]))
        self.assertFalse(a_droit(dentiste.utilisateur, "circuit.appeler", self.d.centre, self.d.svc["ACC"]))

    def test_migration_des_anciens_comptes(self):
        migration = importlib.import_module("comptes.migrations.0010_roles_soignant")
        echo = self.d.agent("echo_ancien", "Échographie")               # ancien rôle, sans service coché
        infirmier = self.d.agent("inf_ancien", "Infirmerie", ["INF"])
        migration.vers_soignant(apps, None)
        a_echo = AffectationUtilisateur.objects.get(utilisateur=echo, centre=self.d.centre)
        a_inf = AffectationUtilisateur.objects.get(utilisateur=infirmier, centre=self.d.centre)
        self.assertEqual((a_echo.groupe.name, a_inf.groupe.name), ("Soignant", "Soignant"))
        self.assertEqual(list(AffectationService.objects.filter(affectation=a_echo).values_list("service__code", flat=True)),
                         ["ECH"])                                      # son service, pas tous
        self.assertTrue(est_relais_possible(a_inf))                     # l'ancien infirmier remplace toujours l'accueil

    def test_case_administrateur_de_la_plateforme(self):
        plateforme = Utilisateur.objects.create_superuser("plateforme", password="mot-de-passe-1")
        self.client.force_login(plateforme)
        page = self.client.get(reverse("admin:comptes_utilisateur_add"))
        self.assertContains(page, 'name="admin_plateforme"')
        self.assertNotContains(page, 'name="type_compte"')
        compte = self.medecin
        fiche = reverse("admin:comptes_utilisateur_change", args=[compte.pk])
        page = self.client.get(fiche)
        donnees = {}
        formulaire = page.context["adminform"].form
        import datetime

        from django.utils import timezone

        for nom in formulaire.fields:
            valeur = formulaire[nom].value()
            if isinstance(valeur, datetime.datetime):        # champ date + heure découpé en deux
                valeur = timezone.localtime(valeur)
                donnees[f"{nom}_0"], donnees[f"{nom}_1"] = valeur.strftime("%d/%m/%Y"), valeur.strftime("%H:%M:%S")
            elif valeur not in (None, False) and nom != "password":
                donnees[nom] = valeur
        for inline in page.context["inline_admin_formsets"]:
            fs = inline.formset
            donnees.update({f"{fs.prefix}-TOTAL_FORMS": len(fs.forms), f"{fs.prefix}-INITIAL_FORMS": fs.initial_form_count(),
                            f"{fs.prefix}-MIN_NUM_FORMS": 0, f"{fs.prefix}-MAX_NUM_FORMS": 1000})
            for f in fs.forms:
                for nom in f.fields:
                    valeur = f[nom].value()
                    if valeur not in (None, False):
                        donnees[f"{f.prefix}-{nom}"] = valeur
        donnees["admin_plateforme"] = "on"
        reponse = self.client.post(fiche, donnees)
        self.assertEqual(reponse.status_code, 302, (
            reponse.context["adminform"].form.errors if reponse.context else "",
            [f.errors for i in reponse.context["inline_admin_formsets"] for f in i.formset.forms]
            if reponse.context else ""))
        compte.refresh_from_db()
        self.assertEqual(compte.type_compte, Utilisateur.TypeCompte.ADMINISTRATEUR)
        donnees.pop("admin_plateforme")
        self.client.post(fiche, donnees)
        compte.refresh_from_db()
        self.assertEqual(compte.type_compte, Utilisateur.TypeCompte.AGENT)
