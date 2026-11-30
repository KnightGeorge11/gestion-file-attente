"""
30/11/2026 (mediflow, compte « medecin ») : après « Valider la salle », le
médecin était envoyé sur un service qui n'est pas le sien (adresse restée
d'une autre session) et voyait « Action non autorisée ».
"""

from urllib.parse import urlencode

from django.urls import reverse

from .test_vues import BaseVues


class SalleEtServiceTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.connecter(self.medecin, self.d.centre, salle_indiquee=False)
        self.sien = self.d.svc["MED"]
        self.autre = self.d.svc["DEN"]

    def test_service_d_un_autre_renvoie_a_ses_services_sans_demander_la_salle(self):
        reponse = self.client.get(reverse("circuit:guichet", args=[self.autre.pk]))
        self.assertRedirects(reponse, reverse("accueil"), fetch_redirect_response=False)
        reponse = self.client.get(reverse("accueil"), follow=True)
        self.assertContains(reponse, "vos services : voici les vôtres")
        self.assertContains(reponse, "Indiquer votre salle")        # la salle, pour son propre service
        self.assertEqual(reponse.request["QUERY_STRING"],
                         urlencode({"next": reverse("circuit:guichet", args=[self.sien.pk])}))

    def test_rien_n_est_montre_du_service_d_un_autre(self):
        self.connecter(self.medecin, self.d.centre)   # salle déjà indiquée
        reponse = self.client.get(reverse("circuit:guichet", args=[self.autre.pk]))
        self.assertEqual(reponse.status_code, 302)
        self.assertNotIn(self.autre.nom.encode(), reponse.content)

    def test_apres_le_choix_du_centre_pas_d_erreur(self):
        reponse = self.client.post(
            reverse("centres:selection") + "?" + urlencode({"next": reverse("circuit:guichet", args=[self.autre.pk])}),
            {"centre_id": self.d.centre.pk}, follow=True)
        self.assertEqual(reponse.status_code, 200)
        self.assertNotContains(reponse, "Accès refusé")

    def test_son_service_demande_toujours_la_salle(self):
        reponse = self.client.get(reverse("circuit:guichet", args=[self.sien.pk]))
        self.assertRedirects(reponse, reverse("circuit:ma_salle") + "?" + urlencode(
            {"next": reverse("circuit:guichet", args=[self.sien.pk])}), fetch_redirect_response=False)

    def test_apres_la_salle_retour_a_l_accueil_si_le_service_n_est_pas_le_sien(self):
        adresse = reverse("circuit:ma_salle") + "?" + urlencode(
            {"next": reverse("circuit:guichet", args=[self.autre.pk])})
        reponse = self.client.post(adresse, {"salle": "1"}, follow=True)
        self.assertEqual(reponse.status_code, 200)
        self.assertEqual(reponse.request["PATH_INFO"], reverse("circuit:guichet", args=[self.sien.pk]))
        self.assertNotContains(reponse, "Accès refusé")

    def test_apres_la_salle_retour_a_son_service(self):
        adresse = reverse("circuit:ma_salle") + "?" + urlencode(
            {"next": reverse("circuit:guichet", args=[self.sien.pk])})
        reponse = self.client.post(adresse, {"salle": "1"})
        self.assertRedirects(reponse, reverse("circuit:guichet", args=[self.sien.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("circuit:guichet", args=[self.sien.pk])).status_code, 200)
