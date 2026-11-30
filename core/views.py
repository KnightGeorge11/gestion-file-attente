from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect


@login_required
def accueil(request):
    """
    Page d'arrivée après connexion : choix du centre puis des services.
    Un agent qui n'a qu'un service arrive directement à son poste (28/11/2026) :
    un clic de moins à chaque connexion. La page « Services » reste dans le menu.
    """
    centre = getattr(request, "centre_actif", None)
    if centre is None:
        return redirect("centres:selection")
    from centres.models import Service
    from comptes.access import utilisateur_peut_acceder_service

    accessibles = [
        service.pk
        for service in Service.objects.filter(centre=centre, actif=True)
        if utilisateur_peut_acceder_service(request.user, centre, service)
    ]
    if len(accessibles) == 1:
        return redirect("circuit:guichet", accessibles[0])
    return redirect("circuit:guichets")
