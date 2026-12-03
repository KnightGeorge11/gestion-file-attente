"""
Page « Mes notifications » rangée (décision du 03/12/2026) : trois colonnes
(nouvelles, en cours, traitées), la demande ouverte en détail à côté, et des
filtres (numéro, période, origine, tri).
"""

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from circuit import services
from circuit.models import Notification, Ticket

from .test_vues import BaseVues


class NotificationsTriTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.n = []
        for _ in range(3):
            ticket = services.emettre_ticket(self.d.centre, Ticket.Mode.AUTRE, motif=self.d.motif)
            self.n.append(services.transmettre_demande(ticket.demande, self.accueil, destinataire=self.medecin))
        services.repondre_notification(self.n[0], self.medecin, "TRAITEE")        # traitée
        services.repondre_notification(self.n[1], self.medecin, "EN_COURS")       # en cours
        self.connecter(self.medecin, self.d.centre)                               # n[2] : nouvelle

    def page(self, **filtres):
        page = self.client.get(reverse("circuit:notifications"), filtres)
        self.assertEqual(page.status_code, 200)
        return page

    @staticmethod
    def colonnes(page):
        return {cle: [n.pk for n in liste] for cle, _, _, liste in page.context["colonnes"]}

    def test_trois_colonnes_et_la_nouvelle_ouverte(self):
        page = self.page()
        self.assertEqual(self.colonnes(page),
                         {"nouvelles": [self.n[2].pk], "en_cours": [self.n[1].pk], "traitees": [self.n[0].pk]})
        self.assertEqual(page.context["ouverte"], self.n[2])
        self.assertContains(page, "Répondre")

    def test_ouvrir_une_autre_demande(self):
        page = self.page(n=self.n[0].pk)
        self.assertEqual(page.context["ouverte"], self.n[0])
        self.assertContains(page, 'aria-current="true"')
        self.assertEqual(self.page(n=999999).context["ouverte"], self.n[2])     # inconnue : la première nouvelle

    def test_reponse_garde_la_demande_et_les_filtres(self):
        reponse = self.client.post(reverse("circuit:notifications"),
                                   {"notification": self.n[2].pk, "statut": "RECUE", "periode": "30j"})
        self.assertRedirects(reponse, f"{reverse('circuit:notifications')}?periode=30j&n={self.n[2].pk}",
                             fetch_redirect_response=False)
        page = self.page(periode="30j", n=self.n[2].pk)
        self.assertIn(self.n[2].pk, self.colonnes(page)["en_cours"])

    def test_recherche_par_numero_et_tri(self):
        cible = self.n[2].demande.ticket.numero
        self.assertEqual(sum(self.colonnes(self.page(numero=cible.lower())).values(), []), [self.n[2].pk])
        recentes = [n.pk for n in self.page().context["notifications"]]
        self.assertEqual([n.pk for n in self.page(tri="anciennes").context["notifications"]], list(reversed(recentes)))
        numeros = [n.demande.ticket.numero for n in self.page(tri="ticket").context["notifications"]]
        self.assertEqual(numeros, sorted(numeros))

    def test_periode_et_origine(self):
        Notification.objects.filter(pk=self.n[2].pk).update(date=timezone.now() - timedelta(days=20))
        self.assertEqual(len(self.page().context["notifications"]), 2)               # 7 jours par défaut
        self.assertEqual(len(self.page(periode="30j").context["notifications"]), 3)
        self.assertEqual(self.page(periode="tout", origine="medecin").context["notifications"], [])
        self.assertEqual(len(self.page(periode="tout", origine="autre").context["notifications"]), 3)

    def test_valeurs_inconnues_ignorees(self):
        page = self.page(periode="y", tri="z", origine="w", n="abc")
        self.assertEqual((page.context["periode"], page.context["tri"]), ("7j", "recentes"))
        self.assertEqual(len(page.context["notifications"]), 3)
