// Par défaut, l'API est servie par la même origine (proxy Vite en dev, nginx en prod).
// Pour l'application Android, définir VITE_API_BASE_URL au moment du build,
// ex. https://api.mon-domaine.com
const baseUrl = (import.meta.env.VITE_API_BASE_URL || window.location.origin).replace(/\/+$/, "");

export const API_URL = `${baseUrl}/api`;
export const WS_URL = `${baseUrl.replace(/^http/, "ws")}/ws/commandes`;
