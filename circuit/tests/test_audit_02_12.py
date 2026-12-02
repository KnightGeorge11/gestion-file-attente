"""
Audit de mediflow du 02/12/2026 : corrections des groupes 1 à 3 (graves,
incohérences entre l'administration et l'application, borne et écrans).
"""

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from centres.models import AppareilEcran, Borne, Centre
from circuit import services
from circuit.annonce_vocale import texte_annonce
from circuit.models import EntreeFile, ReservationQuota
from comptes.models import AffectationService, AffectationUtilisateur, Utilisateur, salle_lisible
from comptes.permissions import a_droit
from core.suppression import plan, supprimer_en_cascade
from parcours.simple import publier_nouveau_chemin

from .base import LUNDI_MATIN, a_heure
from .test_vues import BaseVues


class GravesTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.plateforme = Utilisateur.objects.create_superuser("plateforme", password="mot-de-passe-1")

    def test_supprimer_l_agent_designe_garde_le_service(self):
        doublon = Utilisateur.objects.create_user("doublon", password="mot-de-passe-1")
        medecin = self.d.svc["MED"]
        medecin.destinataire_demandes = doublon
        medecin.save()
        ordre, a_vider, _ = plan([doublon])
        self.assertNotIn(medecin, ordre)                                   # le service n'est plus emporté
        supprimer_en_cascade([doublon], self.plateforme)
        medecin.refresh_from_db()
        self.assertIsNone(medecin.destinataire_demandes)
        self.assertTrue(medecin.files.exists())

    def test_soignant_sans_service_n_a_acces_a_rien(self):
        soignant = self.d.agent("soin_vide", "Soignant")
        AffectationService.objects.filter(affectation__utilisateur=soignant).delete()
        for code in ("MED", "ACC", "DEN", "PHA"):
            self.assertFalse(a_droit(soignant, "circuit.appeler", self.d.centre, self.d.svc[code]), code)
        avec = self.d.agent("soin_den", "Soignant", ["DEN"])
        self.assertTrue(a_droit(avec, "circuit.appeler", self.d.centre, self.d.svc["DEN"]))
        self.assertFalse(a_droit(avec, "circuit.appeler", self.d.centre, self.d.svc["MED"]))

    def test_un_agent_ne_coupe_pas_la_tv(self):
        tv = AppareilEcran.objects.create(jeton="j1", code="1234", centre=self.d.centre,
                                         derniere_activite=timezone.now())
        self.connecter(self.accueil, self.d.centre)
        reponse = self.client.post(reverse("circuit:ecran_wifi_choisir"), {"appareil": tv.pk, "action": "arreter"})
        self.assertEqual(reponse.status_code, 403)
        tv.refresh_from_db()
        self.assertEqual(tv.centre, self.d.centre)

    def test_place_du_dentiste_decomptee_au_dentiste_seulement(self):
        publier_nouveau_chemin(self.d.parcours["D"], [self.d.svc[c].pk for c in ("INF", "DEN")])
        infirmier = self.d.agent("inf_q", "Soignant", ["INF"])
        dentiste = self.d.agent("den_q", "Soignant", ["DEN"])
        with a_heure(LUNDI_MATIN):
            ticket = self.d.ticket("D")
            if self.d.entree(ticket).file.service.est_accueil:
                self.d.accueillir(ticket, self.accueil)
            self.assertEqual(services.service_du_quota(ticket), self.d.svc["DEN"].pk)
            entree = self.d.entree(ticket)
            self.assertEqual(entree.file.service.code, "INF")
            services.appeler(entree.file, infirmier, entree=entree)
            services.prendre_en_charge(entree, infirmier)
            self.assertEqual(ticket.reservation_active().statut, ReservationQuota.Statut.RESERVEE)
            services.terminer(entree, infirmier)
            entree = EntreeFile.objects.get(passage__ticket=ticket, statut="EN_ATTENTE")
            services.appeler(entree.file, dentiste, entree=entree)
            services.prendre_en_charge(entree, dentiste)
        self.assertEqual(ticket.reservation_active().statut, ReservationQuota.Statut.CONSOMMEE)


class AdministrationTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.plateforme = Utilisateur.objects.create_superuser("plateforme", password="mot-de-passe-1")

    def test_anciens_roles_plus_proposes_dans_l_administration(self):
        from comptes.admin import roles_proposes

        noms = set(roles_proposes().values_list("name", flat=True))
        self.assertIn("Soignant", noms)
        self.assertFalse(noms & {"Infirmerie", "Dentiste", "Échographie"})

    def test_type_de_compte_suit_le_role(self):
        compte = self.d.agent("devient_admin", "Accueil", ["ACC"])
        self.assertEqual(compte.type_compte, Utilisateur.TypeCompte.AGENT)
        affectation = AffectationUtilisateur.objects.get(utilisateur=compte, centre=self.d.centre)
        affectation.groupe = Group.objects.get(name="Administrateur de centre")
        affectation.save()
        compte.refresh_from_db()
        self.assertEqual(compte.type_compte, Utilisateur.TypeCompte.ADMIN_CENTRE)
        self.assertTrue(compte.is_staff)
        affectation.groupe = Group.objects.get(name="Accueil")
        affectation.save()
        compte.refresh_from_db()
        self.assertEqual(compte.type_compte, Utilisateur.TypeCompte.AGENT)

    def test_case_plateforme_dit_la_verite_pour_un_superutilisateur(self):
        self.client.force_login(self.plateforme)
        autre = Utilisateur.objects.create_superuser("autre_super", password="mot-de-passe-1")
        page = self.client.get(reverse("admin:comptes_utilisateur_change", args=[autre.pk]))
        self.assertTrue(page.context["adminform"].form.fields["admin_plateforme"].initial)

    def test_code_du_centre_en_majuscules_et_unique(self):
        centre = Centre(code=" bzn ", nom="Bazar Neuf")
        centre.full_clean()
        self.assertEqual(centre.code, "BZN")
        centre.save()
        with self.assertRaises(ValidationError):
            Centre(code="bzn", nom="Doublon").full_clean()

    def test_salle_tapee_en_chiffre_annoncee_salle(self):
        self.assertEqual(salle_lisible(" 2 "), "Salle 2")
        self.assertEqual(salle_lisible("Salle 3"), "Salle 3")
        appel = type("A", (), {"numero_ticket": "M001", "nom_service": "Médecin", "poste": "1"})()
        self.assertEqual(texte_annonce(appel), "Ticket M 1, Médecin, Salle 1")

    def test_profil_plateforme_cache_a_l_administrateur_de_centre(self):
        AffectationUtilisateur.objects.create(utilisateur=self.plateforme, centre=self.d.centre, actif=False)
        admin_c = self.d.agent("admin_c", "Administrateur de centre")
        self.connecter(admin_c, self.d.centre)
        reponse = self.client.get(reverse("comptes:profil", args=[self.plateforme.pk]))
        self.assertEqual(reponse.status_code, 404)


class BorneEcransTests(BaseVues):
    def test_borne_jeton_expire_revient_seule(self):
        borne = Borne(centre=self.d.centre, code="B9", libelle="Borne entrée")
        borne.generer_cle()
        borne.save()
        client = Client(enforce_csrf_checks=True)
        from .base import activer_borne

        activer_borne(client, borne)
        reponse = client.post(reverse("circuit:borne_emettre"), {"mode": "EXTERNE"})
        self.assertEqual(reponse.status_code, 403)
        self.assertContains(reponse, 'http-equiv="refresh"', status_code=403)
        self.assertContains(reponse, reverse("circuit:borne"), status_code=403)

    def test_page_ecran_retient_les_appels_vus(self):
        page = self.client.get(reverse("circuit:ecran_salle", args=[self.d.centre.code]))
        if page.status_code == 200:
            self.assertContains(page, "vus.has(a.id)")
            self.assertContains(page, f"&c={self.d.centre.pk}")


class GroupeQuatreTests(BaseVues):
    """Décisions du 02/12/2026 sur le groupe 4 de l'audit."""

    def test_reserve_accueil_n_a_plus_d_effet(self):
        parcours = self.d.parcours["M"]
        parcours.reserve_accueil = True
        parcours.save()
        self.d.centre.accueil_delivre_tickets = False
        self.d.centre.save()
        borne = Borne(centre=self.d.centre, code="B8", libelle="Libre-service")
        borne.generer_cle()
        borne.save()
        self.assertIn(parcours, borne.parcours_proposes())
        ticket = services.emettre_ticket(self.d.centre, "EXTERNE", parcours=parcours)
        self.assertEqual(ticket.numero, "M001")

    def test_etapes_publiees_reservees_a_la_plateforme(self):
        from django.contrib.auth.models import Permission

        from parcours.admin import EtapeParcoursInline
        from parcours.models import EtapeParcours, ParcoursVersion

        version = self.d.parcours["M"].version_publiee()
        inline = EtapeParcoursInline(ParcoursVersion, __import__("django.contrib.admin", fromlist=["site"]).site)
        admin_c = self.d.agent("admin_c4", "Administrateur de centre")
        admin_c.user_permissions.add(*Permission.objects.filter(codename__in=[
            "add_etapeparcours", "change_etapeparcours", "delete_etapeparcours"]))
        requete = type("R", (), {"user": admin_c})()
        self.assertFalse(inline.has_change_permission(requete, version))
        plateforme = Utilisateur.objects.create_superuser("plateforme4", password="mot-de-passe-1")
        requete.user = plateforme
        self.assertTrue(inline.has_change_permission(requete, version))
        self.assertTrue(EtapeParcours.objects.filter(version=version).exists())

    def test_filtre_soignant_sans_service(self):
        vide = self.d.agent("soin_sans", "Soignant")
        AffectationService.objects.filter(affectation__utilisateur=vide).delete()
        self.d.agent("soin_avec", "Soignant", ["DEN"])
        plateforme = Utilisateur.objects.create_superuser("plateforme5", password="mot-de-passe-1")
        self.client.force_login(plateforme)
        page = self.client.get(reverse("admin:comptes_utilisateur_changelist") + "?soignant_sans_service=1")
        self.assertEqual([u.username for u in page.context["cl"].result_list], ["soin_sans"])


class TexteSansBoutonTests(BaseVues):
    """« Non » à la borne : le texte ne promet plus un transfert qui n'existe pas (02/12/2026)."""

    def test_choix_non_dit_la_verite(self):
        from centres.admin import ServiceForm

        libelle = dict(ServiceForm.A_LA_BORNE)["non"]
        self.assertNotIn("transfert", libelle)
        self.assertIn("chemin d'un autre service", libelle)
        plateforme = Utilisateur.objects.create_superuser("plateforme6", password="mot-de-passe-1")
        self.connecter(plateforme, self.d.centre)
        page = self.client.get(reverse("circuit:bornes"))
        self.assertNotContains(page, "atteint que par transfert")
        self.assertContains(page, "chemin d'un autre service")
