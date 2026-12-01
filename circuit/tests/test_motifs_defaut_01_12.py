"""
01/12/2026 : motifs « Autre » par défaut. Un centre créé dans l'administration
les reçoit ; un centre qui n'en a pas (ou pas tous) les ajoute d'un clic dans
Réglages, sans toucher aux motifs déjà personnalisés.
"""

from django.urls import reverse

from centres.models import Borne, Centre
from circuit.models import MOTIFS_AUTRE_PAR_DEFAUT, MotifDemande
from comptes.models import Utilisateur

from .base import activer_borne
from .test_vues import BaseVues


class MotifsParDefautTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.admin = self.d.agent("admin_c", "Administrateur de centre")
        self.connecter(self.admin, self.d.centre)
        MotifDemande.objects.filter(centre=self.d.centre).delete()

    def libelles(self, centre=None):
        return list(MotifDemande.objects.filter(centre=centre or self.d.centre)
                    .order_by("ordre").values_list("libelle", flat=True))

    def test_bouton_propose_quand_il_manque_des_motifs(self):
        page = self.client.get(reverse("centres:reglages"))
        self.assertContains(page, "Ajouter les motifs par défaut (6)")

    def test_un_clic_ajoute_les_six_motifs_a_la_borne(self):
        reponse = self.client.post(reverse("centres:reglages_motif"), {"action": "defauts"}, follow=True)
        self.assertEqual(self.libelles(), MOTIFS_AUTRE_PAR_DEFAUT)
        self.assertContains(reponse, "6 motif(s) ajouté(s)")
        self.assertNotContains(reponse, "Ajouter les motifs par défaut")       # bouton disparu
        borne = Borne(centre=self.d.centre, code="B9", libelle="Borne entrée")
        borne.generer_cle()
        borne.save()
        activer_borne(self.client, borne)
        self.assertContains(self.client.get(reverse("circuit:borne")), "Rencontrer le médecin en chef")

    def test_motifs_personnalises_et_retires_gardes(self):
        MotifDemande.objects.create(centre=self.d.centre, libelle="Retrait de résultats", ordre=1)
        MotifDemande.objects.create(centre=self.d.centre, libelle="ENTRETIEN", ordre=2, actif=False)
        self.client.post(reverse("centres:reglages_motif"), {"action": "defauts"})
        libelles = self.libelles()
        self.assertEqual(libelles[:2], ["Retrait de résultats", "ENTRETIEN"])    # en tête, inchangés
        self.assertEqual(len(libelles), 7)                                       # « Entretien » pas doublé
        self.assertFalse(MotifDemande.objects.get(centre=self.d.centre, libelle="ENTRETIEN").actif)
        self.client.post(reverse("centres:reglages_motif"), {"action": "defauts"})
        self.assertEqual(len(self.libelles()), 7)                                # deuxième clic : rien

    def test_reserve_aux_administrateurs(self):
        self.connecter(self.accueil, self.d.centre)
        self.client.post(reverse("centres:reglages_motif"), {"action": "defauts"})
        self.assertEqual(self.libelles(), [])

    def test_centre_cree_dans_l_administration_a_ses_motifs(self):
        plateforme = Utilisateur.objects.create_superuser("plateforme", password="mot-de-passe-1")
        self.client.force_login(plateforme)
        page = self.client.get(reverse("admin:centres_centre_add"))
        donnees = {}
        formulaire = page.context["adminform"].form
        for nom in formulaire.fields:
            valeur = formulaire[nom].value()
            if valeur not in (None, False, ""):
                donnees[nom] = valeur
        donnees.update({"nom": "Bazar Neuf", "code": "BZN", "actif": "on"})
        for inline in page.context["inline_admin_formsets"]:
            fs = inline.formset
            donnees.update({f"{fs.prefix}-TOTAL_FORMS": 0, f"{fs.prefix}-INITIAL_FORMS": 0,
                            f"{fs.prefix}-MIN_NUM_FORMS": 0, f"{fs.prefix}-MAX_NUM_FORMS": 1000})
        reponse = self.client.post(reverse("admin:centres_centre_add"), donnees)
        self.assertEqual(reponse.status_code, 302, reponse.context and reponse.context["adminform"].form.errors)
        self.assertEqual(self.libelles(Centre.objects.get(code="BZN")), MOTIFS_AUTRE_PAR_DEFAUT)
