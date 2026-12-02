"""
30/11/2026 : un service créé n'apparaissait pas à la borne. Deux causes :
une borne réglée sur une sélection de services ne montrait pas les services
ajoutés après ce réglage ; un service créé dans l'administration n'a pas de
bouton à la borne. La page Borne règle les deux en un clic.
"""

from django.urls import reverse

from centres.models import Borne, Service
from parcours.models import Parcours
from parcours.simple import services_sans_bouton

from .test_vues import BaseVues


class BorneServicesTests(BaseVues):
    def setUp(self):
        super().setUp()
        self.admin = self.d.agent("admin_c", "Administrateur de centre")
        self.connecter(self.admin, self.d.centre)

    def test_page_signale_la_borne_qui_n_affiche_pas_le_service_et_le_corrige(self):
        borne = Borne.objects.create(centre=self.d.centre, code="B1", libelle="Tablette entrée")
        borne.parcours.set([self.d.parcours["M"]])
        page = self.client.get(reverse("circuit:bornes"))
        self.assertContains(page, "Pas affiché sur : Tablette entrée")
        echo = self.d.parcours["E"]
        self.client.post(reverse("circuit:borne_service_partout", args=[echo.pk]))
        self.assertIn(echo, borne.parcours_proposes())
        self.assertIn(self.d.parcours["M"], borne.parcours_proposes())

    def test_parcours_cree_sans_chemin_mis_a_la_borne_en_un_clic(self):
        # Parcours créé dans l'administration : un nom et une lettre, pas de chemin.
        kine_service = Service.objects.create(centre=self.d.centre, code="KIN", nom="Kiné", ordre=50)
        parcours = Parcours.objects.create(centre=self.d.centre, code="KINE", prefixe="K", libelle_borne="Kiné")
        page = self.client.get(reverse("circuit:bornes"))
        self.assertContains(page, "Chemin à choisir")
        self.assertContains(page, '<option value="%s" selected>' % kine_service.pk)   # service deviné par le nom
        borne = Borne.objects.create(centre=self.d.centre, code="B1", libelle="Tablette")
        borne.parcours.set([self.d.parcours["M"]])
        self.client.post(reverse("circuit:borne_service_chemin", args=[parcours.pk]),
                         {"service": kine_service.pk, "par_infirmerie": "1"})
        from parcours.simple import circuit

        self.assertEqual(circuit(parcours), "Accueil → Infirmerie → Kiné")
        self.assertIn(parcours, borne.parcours_proposes())

    def test_parcours_valides_inchanges(self):
        # Parcours de Trello : Accueil → Infirmerie → Médecin, etc. Le bouton
        # « Mettre à la borne » ne peut pas les remplacer.
        from parcours.simple import circuit

        medecin = self.d.parcours["M"]
        avant = circuit(medecin)
        version = medecin.version_publiee()
        dentiste = self.d.svc["DEN"]
        self.client.post(reverse("circuit:borne_service_chemin", args=[medecin.pk]), {"service": dentiste.pk})
        self.assertEqual(circuit(medecin), avant)
        self.assertEqual(medecin.version_publiee(), version)
        # Et aucune version ne contient la pharmacie comme étape.
        from parcours.models import EtapeParcours

        self.assertFalse(EtapeParcours.objects.filter(version__parcours__centre=self.d.centre,
                                                      service__est_pharmacie=True).exists())

    def test_chemin_refuse_vers_la_pharmacie(self):
        parcours = Parcours.objects.create(centre=self.d.centre, code="X", prefixe="X", libelle_borne="X")
        pharmacie = Service.objects.get(centre=self.d.centre, est_pharmacie=True)
        self.client.post(reverse("circuit:borne_service_chemin", args=[parcours.pk]), {"service": pharmacie.pk})
        self.assertIsNone(parcours.version_publiee())

    def test_plus_de_parcours_cree_seul_dans_l_administration(self):
        # Le bouton se crée à partir d'un service (30/11/2026).
        from comptes.models import Utilisateur

        self.client.force_login(Utilisateur.objects.create_superuser("plateforme", password="mot-de-passe-1"))
        self.assertEqual(self.client.get(reverse("admin:parcours_parcours_add")).status_code, 403)

    def test_service_cree_dans_l_administration_propose_en_un_clic(self):
        kine = Service.objects.create(centre=self.d.centre, code="KIN", nom="Kinésithérapie", ordre=50)
        self.assertIn(kine, services_sans_bouton(self.d.centre))
        page = self.client.get(reverse("circuit:bornes"))
        self.assertContains(page, "Pas de bouton à la borne")
        self.assertNotContains(page, "encart attention")   # un état normal, pas une alerte
        self.assertContains(page, 'aria-label="Kinésithérapie à la borne"')   # interrupteur éteint (30/11)
        self.client.post(reverse("circuit:borne_service_ajouter"), {"nom": "Kinésithérapie"})
        parcours = Parcours.objects.get(centre=self.d.centre, libelle_borne="Kinésithérapie")
        self.assertEqual(Service.objects.filter(centre=self.d.centre, nom="Kinésithérapie").count(), 1)
        self.assertNotIn(kine, services_sans_bouton(self.d.centre))
        borne = Borne.objects.create(centre=self.d.centre, code="B9", libelle="Entrée")
        self.assertIn(parcours, borne.parcours_proposes())

    def test_services_deja_a_la_borne_non_signales(self):
        restants = {s.nom for s in services_sans_bouton(self.d.centre)}
        for parcours in Parcours.objects.filter(centre=self.d.centre, actif=True):
            version = parcours.version_publiee()
            if version is not None:
                dernier = version.etapes.order_by("-ordre").first()
                self.assertNotIn(dernier.service.nom, restants)
        self.assertFalse(Service.objects.filter(nom__in=restants, est_accueil=True).exists())

    def test_lettre_prise_indique_les_lettres_libres(self):
        reponse = self.client.post(reverse("circuit:borne_service_ajouter"), {"nom": "Kiné", "lettre": "M"},
                                   follow=True)
        self.assertContains(reponse, "Lettres libres")

    def test_un_agent_ne_peut_pas_afficher_partout(self):
        self.connecter(self.accueil, self.d.centre)
        reponse = self.client.post(reverse("circuit:borne_service_partout", args=[self.d.parcours["M"].pk]))
        self.assertEqual(reponse.status_code, 403)


class ErreursBazaryTests(BaseVues):
    """30/11/2026 (mediflow, centre BAZARY BE) : doublon « Medecin »/« Médecin » et erreur serveur."""

    def setUp(self):
        super().setUp()
        self.connecter(self.d.agent("admin_c", "Administrateur de centre"), self.d.centre)

    def test_service_sans_file_principale_mis_a_la_borne_sans_erreur(self):
        kine = Service.objects.create(centre=self.d.centre, code="KIN", nom="Kiné", ordre=50)
        kine.files.update(par_defaut=False)
        reponse = self.client.post(reverse("circuit:borne_service_ajouter"), {"nom": "Kiné"}, follow=True)
        self.assertEqual(reponse.status_code, 200)
        self.assertContains(reponse, "est proposé à la borne")
        self.assertIsNotNone(kine.file_par_defaut())

    def test_service_sans_aucune_file(self):
        kine = Service.objects.create(centre=self.d.centre, code="KIN", nom="Kiné", ordre=50)
        kine.files.all().delete()
        self.client.post(reverse("circuit:borne_service_ajouter"), {"nom": "Kiné"})
        self.assertIsNotNone(Parcours.objects.get(centre=self.d.centre, libelle_borne="Kiné").version_publiee())

    def test_nom_sans_accent_reprend_le_service_existant(self):
        Service.objects.create(centre=self.d.centre, code="ECO", nom="Échographie 3D", ordre=50)
        avant = Service.objects.filter(centre=self.d.centre).count()
        self.client.post(reverse("circuit:borne_service_ajouter"), {"nom": "echographie 3d"})
        self.assertEqual(Service.objects.filter(centre=self.d.centre).count(), avant)
        parcours = Parcours.objects.get(centre=self.d.centre, libelle_borne="Échographie 3D")
        self.assertTrue(parcours.version_publiee().etapes.filter(service__nom="Échographie 3D").exists())

    def test_bouton_existant_sans_accent_non_double(self):
        libelle = self.d.parcours["M"].libelle_borne
        sans_accent = libelle.replace("é", "e").upper()
        avant = Parcours.objects.filter(centre=self.d.centre).count()
        reponse = self.client.post(reverse("circuit:borne_service_ajouter"), {"nom": sans_accent}, follow=True)
        self.assertContains(reponse, "déjà proposé à la borne")
        self.assertEqual(Parcours.objects.filter(centre=self.d.centre).count(), avant)


class InterrupteursBorneTests(BaseVues):
    """30/11/2026 (exemple B) : un interrupteur par service sur la page Borne."""

    def setUp(self):
        super().setUp()
        self.connecter(self.d.agent("admin_c", "Administrateur de centre"), self.d.centre)

    def test_interrupteurs_allumes_et_eteints(self):
        medecin = self.d.parcours["M"]
        echo = self.d.parcours["E"]
        echo.visible_borne = False
        echo.save()
        page = self.client.get(reverse("circuit:bornes")).content.decode()
        bloc_m = page[page.index(reverse("circuit:borne_service_basculer", args=[medecin.pk])):][:400]
        self.assertIn('aria-checked="true"', bloc_m)
        bloc_e = page[page.index(reverse("circuit:borne_service_basculer", args=[echo.pk])):][:400]
        self.assertIn('aria-checked="false"', bloc_e)
        self.assertIn("Retiré de la borne", page)

    def test_allumer_puis_eteindre(self):
        echo = self.d.parcours["E"]
        self.client.post(reverse("circuit:borne_service_basculer", args=[echo.pk]))
        echo.refresh_from_db()
        self.assertFalse(echo.visible_borne)
        self.client.post(reverse("circuit:borne_service_basculer", args=[echo.pk]))
        echo.refresh_from_db()
        self.assertTrue(echo.visible_borne)

    def test_agent_voit_des_interrupteurs_inactifs(self):
        self.connecter(self.accueil, self.d.centre)
        page = self.client.get(reverse("circuit:bornes"))
        if page.status_code == 200:
            self.assertNotContains(page, 'role="switch"')
