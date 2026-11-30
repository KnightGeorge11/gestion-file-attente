"""
30/11/2026 : à la création d'un service dans l'administration, on choisit
s'il est à la borne (Accueil → service, ou par l'infirmerie) ou seulement
atteint par transfert. Pas de choix par défaut. Les parcours de Trello
(M, D, E, I) ne changent pas.
"""

from django.urls import reverse

from centres.models import Borne, Service
from .test_vues import BaseVues
from comptes.models import Utilisateur
from parcours.models import EtapeParcours, Parcours
from parcours.simple import circuit


class ServiceALaBorneTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.client.force_login(Utilisateur.objects.create_superuser("plateforme", password="mot-de-passe-1"))
        self.url = reverse("admin:centres_service_add")

    def creer(self, nom, a_la_borne, **autres):
        donnees = {"centre": self.d.centre.pk, "nom": nom, "code": nom[:3].upper(), "ordre": 50, "actif": "on",
                   "a_la_borne": a_la_borne}
        page = self.client.get(self.url)
        for formset in page.context["inline_admin_formsets"]:
            prefixe = formset.formset.prefix
            donnees.update({f"{prefixe}-TOTAL_FORMS": 0, f"{prefixe}-INITIAL_FORMS": 0,
                            f"{prefixe}-MIN_NUM_FORMS": 0, f"{prefixe}-MAX_NUM_FORMS": 1000})
        donnees.update(autres)
        return self.client.post(self.url, donnees, follow=True)

    def chemins_trello(self):
        return {code: circuit(self.d.parcours[code]) for code in ("M", "D", "E", "I") if code in self.d.parcours}

    def test_champ_present_a_la_creation_seulement(self):
        self.assertContains(self.client.get(self.url), "À la borne ?")
        medecin = self.d.svc["MED"]
        self.assertNotContains(self.client.get(reverse("admin:centres_service_change", args=[medecin.pk])),
                               "À la borne ?")

    def test_choix_obligatoire(self):
        reponse = self.creer("Kinésithérapie", "")
        self.assertContains(reponse, "Indiquez si les patients peuvent choisir ce service à la borne.")
        self.assertFalse(Service.objects.filter(nom="Kinésithérapie").exists())

    def test_oui_cree_le_bouton_sur_toutes_les_bornes(self):
        borne = Borne.objects.create(centre=self.d.centre, code="B1", libelle="Tablette")
        borne.parcours.set([self.d.parcours["M"]])
        avant = self.chemins_trello()
        reponse = self.creer("Kinésithérapie", "oui")
        self.assertContains(reponse, "est à la borne")
        parcours = Parcours.objects.get(centre=self.d.centre, libelle_borne="Kinésithérapie")
        self.assertEqual(circuit(parcours).split(" → ")[-1], "Kinésithérapie")
        self.assertEqual(len(circuit(parcours).split(" → ")), 2)
        self.assertIn(parcours, borne.parcours_proposes())
        self.assertEqual(self.chemins_trello(), avant)

    def test_oui_par_l_infirmerie(self):
        self.creer("Kinésithérapie", "infirmerie")
        parcours = Parcours.objects.get(centre=self.d.centre, libelle_borne="Kinésithérapie")
        etapes = circuit(parcours).split(" → ")
        self.assertEqual(len(etapes), 3)
        self.assertEqual(etapes[-1], "Kinésithérapie")

    def test_non_pas_de_bouton(self):
        reponse = self.creer("Laboratoire", "non")
        self.assertEqual(reponse.status_code, 200)
        self.assertTrue(Service.objects.filter(centre=self.d.centre, nom="Laboratoire").exists())
        self.assertFalse(Parcours.objects.filter(centre=self.d.centre, libelle_borne="Laboratoire").exists())

    def test_bouton_deja_existant_refuse(self):
        libelle = self.d.parcours["M"].libelle_borne
        reponse = self.creer(libelle, "oui", code="ZZZ")
        self.assertContains(reponse, "existe déjà")
        self.assertEqual(Service.objects.filter(centre=self.d.centre, code="ZZZ").count(), 0)

    def test_service_desactive_refuse(self):
        donnees = {"actif": ""}
        reponse = self.creer("Kinésithérapie", "oui", **donnees)
        self.assertContains(reponse, "Un service désactivé ne peut pas être à la borne.")

    def test_jamais_de_bouton_ni_d_etape_pharmacie(self):
        self.creer("Kinésithérapie", "oui")
        self.assertFalse(EtapeParcours.objects.filter(version__parcours__centre=self.d.centre,
                                                      service__est_pharmacie=True).exists())

    def test_doublon_sans_accent_refuse(self):
        nom = self.d.svc["MED"].nom
        reponse = self.creer(nom.replace("é", "e").lower(), "non", code="ZZY")
        self.assertContains(reponse, "existe déjà dans ce centre")
        self.assertFalse(Service.objects.filter(centre=self.d.centre, code="ZZY").exists())
