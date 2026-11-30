
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect

from core.requetes import entier

from .access import (
    SESSION_CENTRE_KEY,
    centres_autorises,
)


@login_required
def selection_centre(request):
    centres = centres_autorises(request.user)

    from django.utils.http import url_has_allowed_host_and_scheme

    # Page à rouvrir après le choix (28/11/2026), limitée à ce site.
    suite = request.POST.get("next") or request.GET.get("next") or ""
    if not url_has_allowed_host_and_scheme(suite, allowed_hosts={request.get_host()}):
        suite = ""

    if request.method == "POST":
        centre_id = request.POST.get("centre_id")

        centre = centres.filter(id=entier(centre_id)).first()

        if centre is None:
            messages.error(
                request,
                "Vous n'êtes pas autorisé à accéder à ce centre.",
            )
        else:
            request.session[SESSION_CENTRE_KEY] = centre.id
            messages.success(
                request,
                f"Vous travaillez à présent au centre {centre.nom}.",
            )
            return redirect(suite or "accueil")

    centre_actif = None
    centre_id = request.session.get(SESSION_CENTRE_KEY)

    if centre_id:
        centre_actif = centres.filter(id=centre_id).first()

    return render(
        request,
        "centres/selection_centre.html",
        {
            "centres": centres,
            "centre_actif": centre_actif,
            "suite": suite,
        },
    )
