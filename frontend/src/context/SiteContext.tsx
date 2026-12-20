import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { get } from '../api/client';
import type { ManagedSite, Site } from '../api/types';

const STORAGE_KEY = 'omada-docs-site';
const MANAGED_KEY = 'omada-docs-managed-site';

interface SiteCtx {
  siteId: string | undefined;
  sites: Site[];
  setSiteId: (id: string) => void;
  currentSite: Site | undefined;
  managedSiteId: number | undefined;
  managedSites: ManagedSite[];
  setManagedSiteId: (id: number) => void;
  currentManagedSite: ManagedSite | undefined;
  ready: boolean;
}

const Ctx = createContext<SiteCtx | null>(null);

export function SiteProvider({ children }: { children: ReactNode }) {
  const managedQ = useQuery({
    queryKey: ['managed-sites'],
    queryFn: () => get<{ items: ManagedSite[]; default: number | null }>('managed-sites'),
  });
  const [managedSelected, setManagedSelected] = useState<number | null>(() => {
    try {
      const raw = localStorage.getItem(MANAGED_KEY);
      return raw ? Number(raw) : null;
    } catch {
      return null;
    }
  });
  const managedSites = managedQ.data?.items ?? [];
  const managedValid = managedSelected && managedSites.some((s) => s.id === managedSelected) ? managedSelected : null;
  const managedSiteId = managedValid ?? managedQ.data?.default ?? undefined;

  const q = useQuery({
    queryKey: ['sites', managedSiteId],
    queryFn: () => get<{ items: Site[]; default: string | null }>('sites', { managed_site_id: managedSiteId }),
    enabled: managedQ.isSuccess,
  });
  const [selected, setSelected] = useState<string | null>(() => {
    try {
      return localStorage.getItem(STORAGE_KEY);
    } catch {
      return null;
    }
  });
  const sites = q.data?.items ?? [];
  const valid = selected && sites.some((s) => s.key === selected) ? selected : null;
  const siteId = valid ?? q.data?.default ?? undefined;

  useEffect(() => {
    if (managedQ.data && managedSelected && !managedValid) setManagedSelected(null);
  }, [managedQ.data, managedSelected, managedValid]);

  useEffect(() => {
    if (q.data && selected && !valid) setSelected(null);
  }, [q.data, selected, valid]);

  const setSiteId = (id: string) => {
    setSelected(id);
    try {
      localStorage.setItem(STORAGE_KEY, id);
    } catch {
      /* ignore */
    }
  };

  const setManagedSiteId = (id: number) => {
    setManagedSelected(id);
    setSelected(null);
    try {
      localStorage.setItem(MANAGED_KEY, String(id));
      localStorage.removeItem(STORAGE_KEY);
    } catch {
      /* ignore */
    }
  };

  return (
    <Ctx.Provider
      value={{
        siteId,
        sites,
        setSiteId,
        currentSite: sites.find((s) => s.key === siteId),
        managedSiteId,
        managedSites,
        setManagedSiteId,
        currentManagedSite: managedSites.find((s) => s.id === managedSiteId),
        ready: !managedQ.isLoading && !q.isLoading,
      }}
    >
      {children}
    </Ctx.Provider>
  );
}

export function useSite(): SiteCtx {
  const c = useContext(Ctx);
  if (!c) throw new Error('SiteProvider missing');
  return c;
}
