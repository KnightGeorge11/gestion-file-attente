"""
01/12/2026 : le chemin du patient se personnalise depuis la page Borne et
depuis l'administration. Règles Trello : l'accueil d'abord, jamais la
pharmacie, une nouvelle version publiée (les tickets déjà émis gardent la leur).
"""

from django.urls import reverse

from comptes.models import Utilisateur
from parcours.models import ParcoursVersion
from parcours.simple import circuit

from .test_vues import BaseVues


class CheminPersonnaliseTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.connecter(self.d.agent("admin_c", "Administrateur de centre"), self.d.centre)
        self.m = self.d.parcours["M"]
        self.url = reverse("circuit:borne_parcours_chemin", args=[self.m.pk])

    def poster(self, *codes):
        return self.client.post(self.url, {"etape": [self.d.svc[c].pk for c in codes] + ["", ""]}, follow=True)

    def test_page_borne_propose_l_editeur(self):
        page = self.client.get(reverse("circuit:bornes"))
        self.assertContains(page, "Modifier le chemin")
        self.assertContains(page, self.url)
        self.assertContains(page, f'<option value="{self.d.svc["INF"].pk}" selected>')   # étape actuelle cochée

    def test_nouveau_chemin_nouvelle_version_et_tickets_deja_emis_inchanges(self):
        avant = self.d.ticket("M")
        ancienne = self.m.version_publiee()
        reponse = self.poster("MED")
        self.assertContains(reponse, "Nouveau chemin")
        self.assertEqual(circuit(self.m), f"Accueil → {self.d.svc['MED'].nom}")
        self.assertNotEqual(self.m.version_publiee(), ancienne)
        ancienne.refresh_from_db()
        self.assertEqual(ancienne.statut, ParcoursVersion.Statut.ARCHIVEE)
        avant.refresh_from_db()
        self.assertEqual(avant.parcours_version, ancienne)                     # le ticket garde son chemin
        self.assertEqual(self.d.ticket("M").parcours_version, self.m.version_publiee())

    def test_ordre_choisi_respecte(self):
        self.poster("MED", "INF")
        noms = circuit(self.m).split(" → ")
        self.assertEqual(noms[1:], [self.d.svc["MED"].nom, self.d.svc["INF"].nom])

    def test_refus(self):
        ancienne = self.m.version_publiee()
        for codes, message in ((("PHA",), "jamais une étape"),
                               (("MED", "MED"), "deux fois"),
                               ((), "au moins un service"),
                               (("INF", "MED"), "chemin actuel"),
                               (("ACC", "MED"), "toujours la première étape")):
            self.assertContains(self.poster(*codes), message, msg_prefix=str(codes))
        self.assertEqual(self.m.version_publiee(), ancienne)

    def test_service_d_un_autre_centre_refuse(self):
        reponse = self.client.post(self.url, {"etape": [self.b.svc["MED"].pk]}, follow=True)
        self.assertContains(reponse, "services en service de ce centre")

    def test_un_agent_ne_change_pas_le_chemin(self):
        self.connecter(self.accueil, self.d.centre)
        self.assertEqual(self.client.post(self.url, {"etape": [self.d.svc["MED"].pk]}).status_code, 403)

    def test_administration(self):
        self.client.force_login(Utilisateur.objects.create_superuser("plateforme", password="mot-de-passe-1"))
        liste = self.client.get(reverse("admin:parcours_parcours_changelist"))
        url = reverse("admin:parcours_parcours_chemin", args=[self.m.pk])
        self.assertContains(liste, url)
        self.assertContains(self.client.get(reverse("admin:parcours_parcours_change", args=[self.m.pk])), url)
        page = self.client.get(url)
        self.assertContains(page, 'name="etape"')
        self.assertContains(page, 'class="bouton-retour-admin"')
        reponse = self.client.post(url, {"etape": [self.d.svc["MED"].pk, ""]}, follow=True)
        self.assertContains(reponse, "Nouveau chemin")
        self.assertEqual(circuit(self.m), f"Accueil → {self.d.svc['MED'].nom}")
