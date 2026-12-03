"""
Service désactivé : il disparaît de l'interface des utilisateurs (décision du 03/12/2026).
Son historique est gardé ; il revient partout si on le réactive.
"""

from django.urls import reverse

from centres.models import Borne, EcranAffichage
from comptes.models import Utilisateur

from .test_vues import BaseVues


class ServicesDesactivesTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.plateforme = Utilisateur.objects.create_superuser("plateforme7", password="mot-de-passe-1")
        self.dentiste = self.d.svc["DEN"]

    def desactiver(self):
        self.dentiste.actif = False
        self.dentiste.save()

    def test_bouton_de_la_borne_cache_puis_rendu(self):
        borne = Borne(centre=self.d.centre, code="B7", libelle="Entrée")
        borne.generer_cle()
        borne.save()
        parcours = self.d.parcours["D"]
        self.assertIn(parcours, borne.parcours_proposes())
        self.desactiver()
        self.assertNotIn(parcours, borne.parcours_proposes())
        self.assertIn(self.d.parcours["M"], borne.parcours_proposes())        # les autres restent
        self.dentiste.actif = True
        self.dentiste.save()
        self.assertIn(parcours, borne.parcours_proposes())

    def test_page_borne_et_page_services(self):
        self.desactiver()
        self.connecter(self.plateforme, self.d.centre)
        page = self.client.get(reverse("circuit:bornes"))
        lignes = [ligne["parcours"] for ligne in page.context["services_borne"]]
        self.assertNotIn(self.d.parcours["D"], lignes)
        self.assertNotIn(self.dentiste, page.context["services_sans_bouton"])
        page = self.client.get(reverse("circuit:guichets"))
        self.assertNotContains(page, reverse("circuit:guichet", args=[self.dentiste.pk]))

    def test_ecran_et_profil_ne_citent_plus_le_service(self):
        tv = EcranAffichage.objects.create(centre=self.d.centre, code="E1", libelle="TV soins")
        tv.services.set([self.dentiste, self.d.svc["MED"]])
        soignant = self.d.agent("soin_den2", "Soignant", ["DEN", "MED"])
        self.desactiver()
        self.connecter(self.plateforme, self.d.centre)
        page = self.client.get(reverse("circuit:ecran_connexion"))
        tuile = next(a for a in page.context["affichages"] if a.pk == tv.pk)
        self.assertEqual(tuile.services_actifs, [self.d.svc["MED"]])
        page = self.client.get(reverse("comptes:profil", args=[soignant.pk]))
        affectation = page.context["affectations"][0]
        self.assertEqual([s.service for s in affectation.services_actifs], [self.d.svc["MED"]])
        self.assertNotContains(page, self.dentiste.nom)

    def test_soignant_d_un_seul_service_actif_arrive_a_son_poste(self):
        soignant = self.d.agent("soin_den3", "Soignant", ["DEN", "MED"])
        self.desactiver()
        self.connecter(soignant, self.d.centre)
        reponse = self.client.get(reverse("accueil"))
        self.assertRedirects(reponse, reverse("circuit:guichet", args=[self.d.svc["MED"].pk]),
                             fetch_redirect_response=False)
