from django.shortcuts import redirect

class LoginRequiredMiddleware:

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):

        allowed_paths = [
            '/login/',
            '/accounts/',
            '/admin/login/',
        ]

        if (
            not request.user.is_authenticated
            and not any(request.path.startswith(path) for path in allowed_paths)
        ):
            return redirect('login')

        return self.get_response(request)