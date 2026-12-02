from django.apps import AppConfig


class ComptesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'comptes'

    def ready(self):
        from django.contrib.auth.signals import user_logged_in, user_logged_out

        from .presence import oublier_presence

        user_logged_in.connect(oublier_presence, dispatch_uid="presence_connexion")
        user_logged_out.connect(oublier_presence, dispatch_uid="presence_deconnexion")

        # Type du compte (agent / administrateur de centre) déduit du rôle, quel
        # que soit l'endroit où l'affectation change (audit du 02/12/2026).
        from django.db.models.signals import post_delete, post_save

        from .models import AffectationUtilisateur, synchroniser_type_compte

        def _apres_affectation(sender, instance, **kwargs):
            if not kwargs.get("raw"):
                synchroniser_type_compte(instance.utilisateur_id)

        post_save.connect(_apres_affectation, sender=AffectationUtilisateur, weak=False,
                          dispatch_uid="type_compte_affectation_enregistree")
        post_delete.connect(_apres_affectation, sender=AffectationUtilisateur, weak=False,
                            dispatch_uid="type_compte_affectation_supprimee")
