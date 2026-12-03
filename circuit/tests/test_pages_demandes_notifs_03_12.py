"""
Pages rangées (décision du 03/12/2026) :
- « Demandes » (accueil) : trois colonnes (nouvelles, transmises, clôturées)
  et la demande ouverte en détail à côté ;
- « Mes notifications » : version simple, deux onglets (à traiter, traitées),
  une recherche par numéro et une réponse en un clic.
"""

from django.urls import reverse

from circuit import services
from circuit.models import Ticket

from .test_vues import BaseVues


class MesNotificationsSimplesTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.n = []
        for _ in range(3):
            ticket = services.emettre_ticket(self.d.centre, Ticket.Mode.AUTRE, motif=self.d.motif)
            self.n.append(services.transmettre_demande(ticket.demande, self.accueil, destinataire=self.medecin))
        services.repondre_notification(self.n[0], self.medecin, "TRAITEE")        # traitée
        services.repondre_notification(self.n[1], self.medecin, "EN_COURS")       # en cours
        self.connecter(self.medecin, self.d.centre)                               # n[2] : nouvelle

    def page(self, **params):
        page = self.client.get(reverse("circuit:notifications"), params)
        self.assertEqual(page.status_code, 200)
        return page

    @staticmethod
    def pks(page):
        return [n.pk for n in page.context["notifications"]]

    def test_onglet_a_traiter_par_defaut(self):
        page = self.page()
        self.assertEqual(self.pks(page), [self.n[2].pk, self.n[1].pk])
        self.assertEqual(page.context["onglets"], [("a_traiter", "À traiter", 2), ("traitees", "Traitées", 1)])
        self.assertContains(page, '<button name="statut" value="TRAITEE" class="principal">Traitée</button>', html=True)
        self.assertContains(page, "Appeler le visiteur à l")

    def test_onglet_traitees_sans_formulaire(self):
        page = self.page(onglet="traitees")
        self.assertEqual(self.pks(page), [self.n[0].pk])
        self.assertNotContains(page, 'name="statut"')
        self.assertEqual(self.page(onglet="inconnu").context["onglet"], "a_traiter")

    def test_reponse_en_un_clic_garde_l_onglet(self):
        reponse = self.client.post(reverse("circuit:notifications"),
                                   {"notification": self.n[2].pk, "statut": "TRAITEE", "message": "Fait",
                                    "onglet": "a_traiter", "numero": ""})
        self.assertRedirects(reponse, f"{reverse('circuit:notifications')}?onglet=a_traiter",
                             fetch_redirect_response=False)
        self.assertEqual(self.pks(self.page()), [self.n[1].pk])
        self.assertIn(self.n[2].pk, self.pks(self.page(onglet="traitees")))
        self.assertContains(self.page(onglet="traitees"), "Fait")

    def test_recherche_par_numero(self):
        cible = self.n[1].demande.ticket.numero
        self.assertEqual(self.pks(self.page(numero=cible.lower())), [self.n[1].pk])
        self.assertContains(self.page(numero="ZZZ999"), "Rien à traiter pour « ZZZ999 »")


class DemandesEnColonnesTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.t = [services.emettre_ticket(self.d.centre, Ticket.Mode.AUTRE, motif=self.d.motif) for _ in range(3)]
        notif = services.transmettre_demande(self.t[1].demande, self.accueil, destinataire=self.medecin)
        services.transmettre_demande(self.t[2].demande, self.accueil, destinataire=self.medecin)
        services.repondre_notification(self.t[2].demande.notifications.get(), self.medecin, "TRAITEE", "Vu à 9 h")
        services.repondre_notification(notif, self.medecin, "EN_COURS", "J'arrive")
        self.connecter(self.accueil, self.d.centre)

    def page(self, **params):
        page = self.client.get(reverse("circuit:demandes"), params)
        self.assertEqual(page.status_code, 200)
        return page

    def test_trois_colonnes_et_la_nouvelle_ouverte(self):
        page = self.page()
        colonnes = {cle: [d.pk for d in liste] for cle, _, _, liste in page.context["colonnes"]}
        self.assertEqual(colonnes, {"NOUVELLE": [self.t[0].demande.pk], "TRANSMISE": [self.t[1].demande.pk],
                                    "CLOTUREE": [self.t[2].demande.pk]})
        self.assertEqual(page.context["ouverte"], self.t[0].demande)
        self.assertContains(page, "Transmettre la demande")
        self.assertContains(page, "En cours de traitement · ")       # dernière réponse dans la colonne

    def test_ouvrir_une_demande_cloturee(self):
        page = self.page(d=self.t[2].demande.pk)
        self.assertEqual(page.context["ouverte"], self.t[2].demande)
        self.assertContains(page, "Vu à 9 h")
        self.assertNotContains(page, 'name="destinataire"')
        self.assertEqual(self.page(d="abc").context["ouverte"], self.t[0].demande)

    def test_transmettre_revient_sur_la_demande(self):
        demande = self.t[0].demande
        reponse = self.client.post(reverse("circuit:demandes"), {"demande": demande.pk, "destinataire": self.medecin.pk})
        self.assertRedirects(reponse, f"{reverse('circuit:demandes')}?d={demande.pk}", fetch_redirect_response=False)
        demande.refresh_from_db()
        self.assertEqual(demande.statut, "TRANSMISE")
