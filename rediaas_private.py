"""Authentication boundary for the restricted REDIAAS surveillance module."""
from collections.abc import Mapping

def service_account_info(st):
    """Return explicit service account credentials; never accept placeholder data."""
    try:
        raw = st.secrets.get("gcp_service_account", {})
        info = raw.to_dict() if hasattr(raw, "to_dict") else dict(raw)
    except Exception:
        raise RuntimeError("Falta configurar el acceso de servicio.") from None
    required = ("type", "project_id", "private_key", "client_email", "token_uri")
    if any(not isinstance(info.get(k), str) or not info[k].strip() for k in required):
        raise RuntimeError("Acceso de servicio incompleto.")
    if (info["type"] != "service_account" or
        not info["client_email"].endswith(".iam.gserviceaccount.com") or
        "-----BEGIN PRIVATE KEY-----" not in info["private_key"] or
        any("TU_" in info[k] or "xxxxx" in info[k].lower() for k in required)):
        raise RuntimeError("Acceso de servicio sin configurar.")
    return info

def require_active_access(st):
    """Fail closed: no patient data may be read before verified viewer authorization."""
    try:
        config = st.secrets.get("vigilancia", {})
        emails = config.get("allowed_emails", [])
        allowed = {e.strip().casefold() for e in emails
                   if isinstance(e, str) and "@" in e}
        auth = st.secrets.get("auth", {})
        if not allowed or not auth.get("redirect_uri") or not auth.get("cookie_secret"):
            st.info("Vigilancia activa: acceso institucional pendiente de configuración.")
            return False
    except Exception:
        st.info("Vigilancia activa: acceso institucional no configurado.")
        return False
    try:
        if not st.user.is_logged_in:
            st.info("La vigilancia activa requiere acceso autorizado de la UVEH.")
            if st.button("Iniciar sesión con Google", key="rediaas_active_login"):
                st.login("google")
            return False
        email = str(st.user.get("email", "")).strip().casefold()
        if st.user.get("email_verified") is not True or email not in allowed:
            st.warning("Esta cuenta no tiene permiso para la vigilancia activa.")
            if st.button("Cerrar sesión", key="rediaas_active_logout_denied"):
                st.logout()
            return False
        if st.button("Cerrar sesión", key="rediaas_active_logout"):
            st.logout()
            return False
        return True
    except Exception:
        st.warning("No fue posible verificar el acceso. No se consultaron datos.")
        return False
