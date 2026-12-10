import { apiFetch } from './api';
import { useEffect, useState } from 'react';
import { API_BASE_URL } from '../types';

export interface TitleCatalog {
  films: Record<string, string>;
  sources: Record<string, string>;
}

const EMPTY_CATALOG: TitleCatalog = { films: {}, sources: {} };

let cachedCatalog: TitleCatalog | null = null;
let inflightPromise: Promise<TitleCatalog> | null = null;

async function fetchCatalog(): Promise<TitleCatalog> {
  if (cachedCatalog) return cachedCatalog;
  if (!inflightPromise) {
    inflightPromise = apiFetch(`${API_BASE_URL}/api/kb/catalog`)
      .then((res) => { if (!res.ok) throw new Error(); return res.json(); })
      .then((data: TitleCatalog) => {
        cachedCatalog = {
          films: data?.films ?? {},
          sources: data?.sources ?? {},
        };
        return cachedCatalog;
      })
      .catch(() => EMPTY_CATALOG)
      .finally(() => {
        inflightPromise = null;
      });
  }
  return inflightPromise;
}

export function useTitleCatalog() {
  const [catalog, setCatalog] = useState<TitleCatalog>(cachedCatalog ?? EMPTY_CATALOG);

  useEffect(() => {
    let active = true;
    fetchCatalog().then((data) => {
      if (active) setCatalog(data);
    });
    return () => {
      active = false;
    };
  }, []);

  const resolveFilmTitle = (filmId?: string | null): string => {
    if (!filmId) return '';
    const clean = filmId.trim().toUpperCase();
    return catalog.films[clean] || `Phim ${clean}`;
  };

  const resolveSourceTitle = (sourceUri?: string | null): string => {
    if (!sourceUri) return '';
    const clean = sourceUri.replace(/^kb:\/\/lumaplay\//i, '').trim();
    const upper = clean.toUpperCase();
    if (upper.startsWith('TREND_')) return 'Xu hướng phim · Track 2';
    return catalog.sources[upper] || catalog.films[upper] || `Tài liệu ${clean}`;
  };

  return { catalog, resolveFilmTitle, resolveSourceTitle };
}
