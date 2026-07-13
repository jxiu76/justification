from .models import Project


def recent_projects(request):

    if not request.user.is_authenticated:
        return {}

    recent_projects = (
        Project.objects
        .exclude(last_opened_at__isnull=True)
        .order_by("-last_opened_at")[:3]
    )

    return {
        "recent_projects": recent_projects
    }