import { API_URL } from "../config";

const TOKEN_KEY = "access_token";
const SESSION_KEY = "chat_session_id";
export const SESSION_EXPIRED_EVENT = "session-expired";

export const getToken = () => localStorage.getItem(TOKEN_KEY);
export const setToken = (token: string) => localStorage.setItem(TOKEN_KEY, token);
export const clearToken = () => {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(SESSION_KEY);
};

/** Dernière conversation ouverte, reprise après un rechargement de la page. */
export const getSessionId = () => localStorage.getItem(SESSION_KEY);
export const setSessionId = (id: string) => localStorage.setItem(SESSION_KEY, id);

export interface UserDto {
  email: string;
  name: string;
}

export interface ConversationDto {
  session_id: string;
  title: string | null;
  created_at: string;
  status: string;
  last_message: string | null;
}

export interface MessageDto {
  id: number;
  text: string;
  is_user: boolean;
  timestamp: string;
}

export interface CommandeDto {
  id: number;
  nom: string;
  type_viande: string | null;
  legumes: string | null;
  sauces: string | null;
  taille: string | null;
  table_numero: number | null;
  quantite: number;
  prix_total: number | null;
  note: string | null;
  created_at: string;
}

export interface ChatDto {
  response: string;
  commandes: CommandeDto[];
}

/** Erreur dont le message peut être affiché tel quel à l'utilisateur. */
export class ApiError extends Error {}

export const errorMessage = (error: unknown) =>
  error instanceof ApiError ? error.message : "Erreur de connexion avec le serveur.";

/** Appel authentifié. `body` : objet (JSON), FormData ou URLSearchParams. */
export async function api<T>(
  path: string,
  { method = "GET", body }: { method?: string; body?: object } = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  let payload: BodyInit | undefined;
  if (body instanceof FormData || body instanceof URLSearchParams) {
    payload = body;
  } else if (body) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const res = await fetch(`${API_URL}${path}`, { method, headers, body: payload });

  if (res.status === 401 && token) {
    clearToken();
    window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
  }
  if (res.status === 204) return undefined as T;

  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : "Une erreur est survenue.";
    throw new ApiError(detail);
  }
  return data as T;
}
