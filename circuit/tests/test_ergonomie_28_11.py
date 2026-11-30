"""
Ergonomie du 28/11/2026 : moins de clics, mots simples, actions visibles.
Aucune règle métier n'est changée (parcours, préfixes, quotas, pharmacie).
"""

from django.test import RequestFactory
from django.urls import reverse

from centres.access import SESSION_CENTRE_KEY
from circuit import services
from comptes.forms import ConnexionForm

from .test_vues import BaseVues


class ArriveeEtCentreTests(BaseVues):
    def test_un_seul_service_arrive_directement_au_poste(self):
        self.connecter(self.accueil, self.d.centre)
        self.assertRedirects(self.client.get(reverse("accueil")),
                             reverse("circuit:guichet", args=[self.d.svc["ACC"].pk]),
                             fetch_redirect_response=False)

    def test_plusieurs_services_arrive_sur_la_liste(self):
        agent = self.d.agent("polyvalent", "Accueil", ["ACC", "PHA"])
        self.connecter(agent, self.d.centre)
        self.assertRedirects(self.client.get(reverse("accueil")), reverse("circuit:guichets"),
                             fetch_redirect_response=False)

    def test_choix_du_centre_en_un_clic_et_retour_a_la_page_demandee(self):
        agent = self.d.agent("deux_centres", "Accueil", ["ACC"])
        self.b.agent("x", "Accueil")   # second centre existant
        from comptes.models import AffectationUtilisateur
        from django.contrib.auth.models import Group

        AffectationUtilisateur.objects.create(utilisateur=agent, centre=self.b.centre,
                                              groupe=Group.objects.get(name="Accueil"))
        self.client.force_login(agent)
        reponse = self.client.get(reverse("circuit:tickets"))
        self.assertEqual(reponse.status_code, 302)
        self.assertIn("next=", reponse.url)
        page = self.client.get(reponse.url)
        # Un bouton par centre, sans liste déroulante.
        self.assertContains(page, 'name="centre_id" value="%s"' % self.d.centre.pk)
        self.assertNotContains(page, "<select")
        retour = self.client.post(reponse.url, {"centre_id": self.d.centre.pk, "next": reverse("circuit:tickets")})
        self.assertRedirects(retour, reverse("circuit:tickets"), fetch_redirect_response=False)
        self.assertEqual(self.client.session[SESSION_CENTRE_KEY], self.d.centre.pk)

    def test_page_suivante_d_un_autre_site_ignoree(self):
        self.connecter(self.accueil, self.d.centre)
        retour = self.client.post(reverse("centres:selection"),
                                  {"centre_id": self.d.centre.pk, "next": "https://exemple.org/"})
        self.assertRedirects(retour, reverse("accueil"), fetch_redirect_response=False)

    def test_message_de_connexion_sans_jargon(self):
        requete = RequestFactory().post("/connexion/")
        formulaire = ConnexionForm(requete, data={"username": "inconnu", "password": "faux"})
        self.assertFalse(formulaire.is_valid())
        texte = " ".join(formulaire.non_field_errors())
        self.assertIn("Identifiant ou mot de passe incorrect", texte)
        self.assertNotIn("sensible à la casse", texte)


class PosteDeServiceTests(BaseVues):
    def test_prochain_patient_affiche_sans_chercher(self):
        ticket = self.d.ticket("M")
        self.connecter(self.accueil, self.d.centre)
        page = self.client.get(reverse("circuit:guichet", args=[self.d.svc["ACC"].pk]))
        self.assertContains(page, "Prochain patient")
        self.assertContains(page, ticket.numero)

    def test_files_du_service_en_onglets_avec_nombre(self):
        self.d.ticket("M")
        self.connecter(self.accueil, self.d.centre)
        page = self.client.get(reverse("circuit:guichet", args=[self.d.svc["ACC"].pk]))
        if self.d.svc["ACC"].files.filter(actif=True).count() > 1:
            self.assertContains(page, "onglets-file")
            self.assertNotContains(page, 'id="choix-file"')
        # Un seul fil de navigation (l'ancien, en double, est retiré).
        self.assertNotContains(page, '<div class="fil">')

    def test_medecin_sans_second_champ_de_salle(self):
        from comptes.models import AffectationUtilisateur

        affectation = AffectationUtilisateur.objects.get(utilisateur=self.medecin, centre=self.d.centre)
        affectation.salle = "Salle 3"
        affectation.save()
        self.connecter(self.medecin, self.d.centre)
        page = self.client.get(reverse("circuit:guichet", args=[self.d.svc["MED"].pk]))
        self.assertContains(page, '<input type="hidden" name="poste" value="Salle 3">', html=False)
        self.assertNotContains(page, 'placeholder="Salle (facultatif)"')

    def test_accueil_bouton_orienter_les_demandes(self):
        services.emettre_ticket(self.d.centre, "AUTRE", motif=self.d.motif)
        self.connecter(self.accueil, self.d.centre)
        page = self.client.get(reverse("circuit:guichet", args=[self.d.svc["ACC"].pk]))
        self.assertContains(page, "Orienter les demandes")

    def test_demandes_bouton_inactif_tant_qu_aucun_destinataire(self):
        services.emettre_ticket(self.d.centre, "AUTRE", motif=self.d.motif)
        self.connecter(self.accueil, self.d.centre)
        page = self.client.get(reverse("circuit:demandes"))
        self.assertContains(page, "data-un-seul-destinataire")
        self.assertContains(page, "data-besoin-destinataire disabled")


class StatistiquesLisiblesTests(BaseVues):
    def test_attente_et_prise_en_charge_en_tete(self):
        directeur = self.d.agent("dir1", "Direction")
        ticket = self.d.ticket("M")
        self.d.accueillir(ticket, self.accueil)
        self.connecter(directeur, self.d.centre)
        page = self.client.get(reverse("statistiques:tableau"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "attente moyenne avant d'être reçu")
        self.assertContains(page, "durée moyenne d'une consultation ou d'un soin")
        self.assertIn("attente_moy", page.context["stats"])
        self.assertIn("service_plus_attendu", page.context["stats"])
