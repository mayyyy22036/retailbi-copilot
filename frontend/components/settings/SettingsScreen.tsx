"use client";

/** Réglages : nombre d'extraits envoyés au modèle, affichage technique, session, vidage du cache sémantique. */

import { useState, type FormEvent } from "react";
import { Check, Database, RotateCcw, Trash2 } from "lucide-react";

import { Page } from "@/components/ui/Page";
import { Chip, PageHeader, Panel, PanelHeader } from "@/components/ui/primitives";
import { useApp } from "@/context/AppContext";
import { API_URL } from "@/lib/config";
import { invalidateCache } from "@/lib/api";

function Row({ title, description, children }: { title: string; description: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-4 border-b border-line-soft px-[18px] py-4 last:border-b-0">
      <div className="flex max-w-xl flex-col gap-1">
        <p className="text-[13.5px] font-medium text-fg">{title}</p>
        <p className="text-[12.5px] leading-relaxed text-fg-3">{description}</p>
      </div>
      <div className="flex items-center gap-2">{children}</div>
    </div>
  );
}

export function SettingsScreen() {
  const { settings, updateSettings, sessionId, newSession, chat } = useApp();
  const [token, setToken] = useState("");
  const [cacheState, setCacheState] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const purge = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setCacheState(null);
    try {
      const done = await invalidateCache(token.trim());
      setCacheState({ ok: done, text: done ? "Cache vidé : les prochaines questions seront recalculées." : "Le cache n'est pas activé côté API." });
    } catch (err) {
      setCacheState({ ok: false, text: err instanceof Error ? err.message : "Échec" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Page className="max-w-[960px]">
      <PageHeader eyebrow="Système" title="Réglages" description="Préférences gardées dans ce navigateur. Aucune clé ni mot de passe n'est stocké ici." />

      <Panel>
        <PanelHeader title="Copilote" />
        <Row
          title="Nombre d'extraits envoyés au modèle"
          description="Passages de documentation retenus après le reranking (top-k). Plus d'extraits : plus de contexte, mais une réponse plus lente."
        >
          <input
            type="range"
            min={1}
            max={20}
            value={settings.topK}
            onChange={(e) => updateSettings({ topK: Number(e.target.value) })}
            aria-label="Nombre d'extraits"
            className="w-40 accent-[#3D7BFF]"
          />
          <span className="num w-8 text-right text-sm text-fg">{settings.topK}</span>
        </Row>
        <Row title="Afficher le détail technique" description="Ouvre par défaut la requête SQL, les sources et le temps de chaque étape dans les rapports.">
          <button
            type="button"
            role="switch"
            aria-checked={settings.showTechnical}
            onClick={() => updateSettings({ showTechnical: !settings.showTechnical })}
            className={`relative h-5 w-9 rounded-full transition-colors ${settings.showTechnical ? "bg-brand" : "bg-[#243049]"}`}
          >
            <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${settings.showTechnical ? "left-[18px]" : "left-0.5"}`} />
            <span className="sr-only">Afficher le détail technique</span>
          </button>
        </Row>
        <Row title="Session de conversation" description="Les relances (« et en 2019 ? ») s'appuient sur la session. En démarrer une nouvelle efface la conversation.">
          <span className="hidden font-mono text-[11px] text-mute sm:inline">{sessionId}</span>
          <button type="button" className="btn" onClick={newSession} disabled={chat.isBusy}>
            <RotateCcw className="h-3.5 w-3.5" aria-hidden /> Nouvelle session
          </button>
        </Row>
      </Panel>

      <Panel>
        <PanelHeader title="Cache sémantique" icon={<Database className="h-4 w-4 text-mute" aria-hidden />} />
        <form onSubmit={purge}>
          <Row
            title="Vider le cache"
            description="À faire après un rechargement des données. Si l'API définit CACHE_ADMIN_TOKEN, saisissez-le (il n'est pas enregistré)."
          >
            <input
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="Jeton d'administration"
              autoComplete="off"
              aria-label="Jeton d'administration"
              className="h-8 w-48 rounded-ctl border border-line-strong bg-sunk px-2.5 text-[13px] text-fg outline-none placeholder:text-mute focus:border-brand-ring"
            />
            <button type="submit" className="btn" disabled={busy}>
              <Trash2 className="h-3.5 w-3.5" aria-hidden /> Vider
            </button>
          </Row>
        </form>
        {cacheState && (
          <p role="status" className={`px-[18px] pb-4 text-[12.5px] ${cacheState.ok ? "text-ok-fg" : "text-bad-fg"}`}>
            {cacheState.ok && <Check className="mr-1 inline h-3.5 w-3.5" aria-hidden />}
            {cacheState.text}
          </p>
        )}
      </Panel>

      <Panel>
        <PanelHeader title="À propos" />
        <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 px-[18px] py-4 text-[13px]">
          <dt className="text-mute">Adresse de l&apos;API</dt>
          <dd className="font-mono text-fg-2">{API_URL}</dd>
          <dt className="text-mute">Données</dt>
          <dd className="text-fg-2">
            Jeu de données H&amp;M (Kaggle), échantillon de 5 % des clients <Chip tone="warn">stock simulé</Chip>
          </dd>
          <dt className="text-mute">Prix</dt>
          <dd className="text-fg-2">indice normalisé par la source, pas des euros</dd>
        </dl>
      </Panel>
    </Page>
  );
}
