/** Variables publiques lues au build (fichier .env.local, voir .env.local.example). */
export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");
export const CHAT_STREAM_PATH = process.env.NEXT_PUBLIC_CHAT_STREAM_PATH ?? "/api/v1/chat/stream";
export const CHAT_STREAM_URL = `${API_URL}${CHAT_STREAM_PATH}`;
export const HEALTH_URL = `${API_URL}/health`;
/** Préfixe des routes REST de l'API (KPI, métriques, analyses, catalogue). */
export const API_V1 = `${API_URL}/api/v1`;
