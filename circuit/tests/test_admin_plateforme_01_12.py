"""
01/12/2026 : l'administrateur de la plateforme peut tout faire (sauf modifier
l'historique, qui reste en lecture seule) : appeler les patients, avoir une
salle, recevoir une demande « Autre », régler une TV de n'importe quel centre,
supprimer un compte ou une affectation, ajouter une file à un service.
"""

from django.urls import reverse
from django.utils import timezone

from audit.models import JournalAudit
from centres.models import AppareilEcran, EcranAffichage
from circuit import services
from circuit.models import Appel, Ticket
from comptes.models import AffectationUtilisateur, Utilisateur

from .test_vues import BaseVues


class AdministrateurPlateformeTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.plateforme = Utilisateur.objects.create_user(
            "chef_plateforme", password="mot-de-passe-1", type_compte=Utilisateur.TypeCompte.ADMINISTRATEUR)
        self.assertTrue(self.plateforme.is_staff)

    def test_appelle_prend_en_charge_et_termine_comme_un_agent(self):
        ticket = self.d.ticket("D")
        self.d.accueillir(ticket, self.accueil)
        self.connecter(self.plateforme, self.d.centre, salle_indiquee=False)
        dentiste = self.d.svc["DEN"]
        page = self.client.get(reverse("circuit:guichet", args=[dentiste.pk]))
        self.assertEqual(page.status_code, 200)                  # pas de demande de salle obligatoire
        url = lambda action: reverse("circuit:guichet_action", args=[dentiste.pk, action])  # noqa: E731
        self.client.post(url("appeler"), {"file": dentiste.file_par_defaut().pk})
        entree = self.d.entree(ticket)
        self.assertEqual((entree.statut, entree.agent), ("APPELE", self.plateforme))
        self.client.post(url("prendre"), {"file": dentiste.file_par_defaut().pk, "entree": entree.pk})
        self.client.post(url("terminer"), {"file": dentiste.file_par_defaut().pk, "entree": entree.pk})
        entree.refresh_from_db()
        self.assertEqual(entree.statut, "TERMINE")

    def test_l_administrateur_de_centre_n_appelle_toujours_pas(self):
        from circuit.services import ErreurCircuit

        admin_centre = self.d.agent("admin_c", "Administrateur de centre")
        ticket = self.d.ticket("M")
        with self.assertRaisesMessage(ErreurCircuit, "Tout passe d'abord par l'accueil"):
            services.appeler(self.d.file("ACC"), admin_centre, entree=self.d.entree(ticket))

    def test_sa_salle_est_annoncee(self):
        ticket = self.d.ticket("D")
        self.d.accueillir(ticket, self.accueil)
        self.connecter(self.plateforme, self.d.centre, salle_indiquee=False)
        self.assertEqual(self.client.get(reverse("circuit:ma_salle")).status_code, 200)
        self.client.post(reverse("circuit:ma_salle"), {"salle": "Bureau 2"})
        dentiste = self.d.svc["DEN"]
        self.client.post(reverse("circuit:guichet_action", args=[dentiste.pk, "appeler"]),
                         {"file": dentiste.file_par_defaut().pk})
        self.assertEqual(Appel.objects.get(ticket=ticket, service=dentiste).poste, "Bureau 2")

    def test_recoit_une_demande_autre(self):
        from circuit.models import DemandeAutre

        ticket = services.emettre_ticket(self.d.centre, Ticket.Mode.AUTRE, motif=self.d.motif)
        demande = DemandeAutre.objects.get(ticket=ticket)
        services.transmettre_demande(demande, self.accueil, destinataire=self.plateforme)
        self.assertTrue(self.plateforme.notifications_recues.exists())
        self.connecter(self.accueil, self.d.centre)
        self.assertContains(self.client.get(reverse("circuit:demandes")), "chef_plateforme")

    def test_regle_une_tv_d_un_autre_centre(self):
        affichage_b = EcranAffichage.objects.create(centre=self.b.centre, code="E1", libelle="TV B")
        tv = AppareilEcran.objects.create(jeton="j", code="1234", derniere_activite=timezone.now(),
                                          centre=self.b.centre)
        self.connecter(self.plateforme, self.d.centre, salle_indiquee=False)
        reponse = self.client.post(reverse("circuit:ecran_wifi_choisir"),
                                   {"appareil": tv.pk, "action": "regler", "affichage": affichage_b.pk})
        self.assertNotEqual(reponse.status_code, 403)
        tv.refresh_from_db()
        self.assertEqual(tv.affichage, affichage_b)

    def test_supprime_un_compte_jamais_utilise_mais_pas_un_compte_deja_utilise(self):
        self.client.force_login(self.plateforme)
        neuf = Utilisateur.objects.create_user("compte_errone", password="mot-de-passe-1")
        reponse = self.client.post(reverse("admin:comptes_utilisateur_delete", args=[neuf.pk]), {"post": "yes"})
        self.assertEqual(reponse.status_code, 302)
        self.assertFalse(Utilisateur.objects.filter(pk=neuf.pk).exists())
        # Compte déjà utilisé : refus propre (pas d'erreur serveur), il reste.
        JournalAudit.objects.create(utilisateur=self.medecin, action=JournalAudit.Action.CONNEXION)
        page = self.client.get(reverse("admin:comptes_utilisateur_delete", args=[self.medecin.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "sactivez-le plutôt")
        self.client.post(reverse("admin:comptes_utilisateur_delete", args=[self.medecin.pk]), {"post": "yes"})
        self.assertTrue(Utilisateur.objects.filter(pk=self.medecin.pk).exists())
        # Jamais son propre compte.
        self.assertEqual(self.client.get(reverse("admin:comptes_utilisateur_delete",
                                                 args=[self.plateforme.pk])).status_code, 403)

    def test_supprime_une_affectation(self):
        self.client.force_login(self.plateforme)
        affectation = AffectationUtilisateur.objects.filter(utilisateur=self.pharma).first()
        self.client.post(reverse("admin:comptes_affectationutilisateur_delete", args=[affectation.pk]),
                         {"post": "yes"})
        self.assertFalse(AffectationUtilisateur.objects.filter(pk=affectation.pk).exists())

    def test_ajoute_une_file_depuis_la_fiche_du_service(self):
        self.client.force_login(self.plateforme)
        page = self.client.get(reverse("admin:centres_service_change", args=[self.d.svc["MED"].pk]))
        self.assertContains(page, 'id="files-empty"')                 # ligne vide pour une nouvelle file

    def test_tickets_supprimables_mais_pas_crees_a_la_main(self):
        # 01/12/2026 : il supprime les tickets (en cascade) ; on ne crée pas de ticket dans l'administration.
        self.client.force_login(self.plateforme)
        ticket = self.d.ticket("M")
        self.assertEqual(self.client.get(reverse("admin:circuit_ticket_delete", args=[ticket.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:circuit_ticket_add")).status_code, 403)
