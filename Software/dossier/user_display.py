def user_display_label(user):
    if user is None:
        return ""

    email = (getattr(user, "email", "") or "").strip()
    profile = getattr(user, "epd_profile", None)
    username = (getattr(profile, "oidc_username", "") or "").strip()
    if not username:
        local_username = user.get_username()
        if local_username and not local_username.startswith("oidc_"):
            username = local_username

    labels = [value for value in (email, username) if value]
    if labels:
        return " · ".join(dict.fromkeys(labels))

    full_name = user.get_full_name().strip()
    return full_name or "Naam niet beschikbaar"
