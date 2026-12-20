import { useEffect, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Building2, CheckCircle2, ClipboardCheck, Download, Plug, Plus, RefreshCw, Save, Trash2 } from 'lucide-react';
import { del, downloadFile, get, post, put } from '../api/client';
import type { CloudOrganization, ControllerSettings, ManagedSite, ManagedSiteStatus, ReviewStatus } from '../api/types';
import { useAuth } from '../context/AuthContext';
import { useSite } from '../context/SiteContext';
import { useToast } from '../context/ToastContext';
import { Badge, Card, EmptyState, ErrorBox, Field, KeyValue, Modal, PageHeader, Spinner } from '../components/ui';
import { fmtDate, humanize } from '../lib/format';

const STATUS_TONE: Record<ManagedSiteStatus, 'gray' | 'amber' | 'green' | 'blue'> = {
  planned: 'gray',
  deploying: 'amber',
  live: 'green',
  archived: 'blue',
};
const REVIEW_TONE: Record<ReviewStatus, 'gray' | 'amber' | 'green' | 'red'> = {
  not_reviewed: 'gray',
  in_review: 'amber',
  approved: 'green',
  needs_changes: 'red',
};
const CLOUD_REGIONS: Record<string, string> = {
  aps: 'aps1-omada-northbound.tplinkcloud.com',
  euw: 'euw1-omada-northbound.tplinkcloud.com',
  use: 'use1-omada-northbound.tplinkcloud.com',
};
const CHECKLIST_LABELS: Record<string, string> = {
  controller_reachable: 'Controller reachable',
  inventory_synced: 'Inventory synced',
  vlans_documented: 'VLANs documented',
  acl_reviewed: 'ACL reviewed',
  topology_checked: 'Topology checked',
  handover_notes: 'Handover notes written',
};

function DeleteSiteDialog({
  site,
  open,
  busy,
  onCancel,
  onConfirm,
}: {
  site: { id: number; name: string } | null;
  open: boolean;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const [typed, setTyped] = useState('');
  useEffect(() => {
    if (open) setTyped('');
  }, [open, site?.id]);
  return (
    <Modal
      open={open}
      title="Remove site from this app"
      onClose={onCancel}
      footer={
        <>
          <button className="btn-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button className="btn-danger" onClick={onConfirm} disabled={busy || typed !== 'DELETE'}>
            Remove site
          </button>
        </>
      }
    >
      <div className="space-y-3 text-sm text-slate-700 dark:text-slate-300">
        <p>
          This removes <span className="font-semibold">{site?.name ?? 'this site'}</span> from Omada Docs, including its
          synced inventory, documentation, review record and saved controller connection.
        </p>
        <p>The real Omada controller and Omada Cloud are not changed. Saved backup files already on this computer stay in the backup folder.</p>
        <Field label='Type DELETE to confirm'>
          <input
            className="input font-mono"
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            placeholder="DELETE"
            autoComplete="off"
            autoFocus
          />
        </Field>
      </div>
    </Modal>
  );
}

export function ManagedSitesPage() {
  const { isAdmin } = useAuth();
  const { setManagedSiteId } = useSite();
  const toast = useToast();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const q = useQuery({
    queryKey: ['managed-sites'],
    queryFn: () => get<{ items: ManagedSite[] }>('managed-sites'),
  });
  const [name, setName] = useState('');
  const [location, setLocation] = useState('');
  const [contact, setContact] = useState('');
  const [backingUpId, setBackingUpId] = useState<number | null>(null);
  const [removing, setRemoving] = useState<ManagedSite | null>(null);
  const remove = useMutation({
    mutationFn: (site: ManagedSite) => del<{ ok: boolean; default: number | null }>(`managed-sites/${site.id}`, undefined, { confirm: 'DELETE' }),
    onSuccess: (result) => {
      toast.success('Site removed from this app. Omada Cloud was not changed.');
      setRemoving(null);
      void qc.invalidateQueries({ queryKey: ['managed-sites'] });
      if (result.default) setManagedSiteId(result.default);
    },
    onError: (e) => toast.error(e),
  });
  const create = useMutation({
    mutationFn: () => post<ManagedSite>('managed-sites', { name, location, contact, status: 'planned' }),
    onSuccess: (site) => {
      toast.success('Site added.');
      setName('');
      setLocation('');
      setContact('');
      void qc.invalidateQueries({ queryKey: ['managed-sites'] });
      setManagedSiteId(site.id);
      navigate(`/sites/records/${site.id}`);
    },
    onError: (e) => toast.error(e),
  });

  if (q.isLoading) return <Spinner />;
  if (q.error || !q.data) return <ErrorBox error={q.error} />;

  return (
    <div className="space-y-4">
      <PageHeader title="Sites" subtitle="Each site keeps its own controller connection, documentation and review record." />
      {isAdmin && (
        <Card title="Add site" icon={<Plus className="h-4 w-4 text-slate-500" />}>
          <form
            className="grid gap-3 sm:grid-cols-4"
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              create.mutate();
            }}
          >
            <Field label="Name">
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} required />
            </Field>
            <Field label="Location">
              <input className="input" value={location} onChange={(e) => setLocation(e.target.value)} />
            </Field>
            <Field label="Contact">
              <input className="input" value={contact} onChange={(e) => setContact(e.target.value)} />
            </Field>
            <div className="flex items-end">
              <button className="btn-primary w-full" disabled={create.isPending || !name.trim()}>
                Add site
              </button>
            </div>
          </form>
        </Card>
      )}
      {q.data.items.length === 0 ? (
        <EmptyState icon={<Building2 className="h-8 w-8" />}>No sites yet. Add a planned site to start a record.</EmptyState>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {q.data.items.map((site) => (
            <div key={site.id} className="card p-4 hover:shadow-md">
              <Link to={`/sites/records/${site.id}`} className="block" onClick={() => setManagedSiteId(site.id)}>
                <div className="mb-2 flex items-start justify-between gap-2">
                  <div>
                    <div className="font-semibold">{site.name}</div>
                    <div className="text-xs text-slate-500">{site.location || 'No location recorded'}</div>
                  </div>
                  <Badge tone={STATUS_TONE[site.status]}>{humanize(site.status)}</Badge>
                </div>
                <div className="flex flex-wrap gap-2 text-xs text-slate-500">
                  <Badge tone={REVIEW_TONE[site.review_status]}>{humanize(site.review_status)}</Badge>
                  <span>{site.device_count} devices</span>
                  <span>{site.last_sync_at ? `Synced ${fmtDate(site.last_sync_at)}` : 'Not synced'}</span>
                </div>
              </Link>
              {isAdmin && site.configured && (
                <button
                  className="btn-secondary mt-3 w-full justify-center"
                  disabled={backingUpId !== null}
                  onClick={() => {
                    setBackingUpId(site.id);
                    void downloadFile(`managed-sites/${site.id}/controller-backup`, undefined, `${site.name}-backup.cfg`, 'POST')
                      .then((r) => toast.success(r.savedPath ? `Backup saved to ${r.savedPath}` : 'Backup downloaded.'))
                      .catch((e: unknown) => toast.error(e))
                      .finally(() => setBackingUpId(null));
                  }}
                >
                  <Download className="h-4 w-4" /> {backingUpId === site.id ? 'Creating backup…' : 'Backup this site'}
                </button>
              )}
              {isAdmin && (
                <button className="btn-ghost mt-2 w-full justify-center text-red-600" onClick={() => setRemoving(site)}>
                  <Trash2 className="h-4 w-4" /> Remove site
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      <DeleteSiteDialog
        site={removing}
        open={!!removing}
        busy={remove.isPending}
        onCancel={() => setRemoving(null)}
        onConfirm={() => removing && remove.mutate(removing)}
      />
    </div>
  );
}

export function ManagedSiteDetailPage() {
  const { id } = useParams();
  const siteId = Number(id);
  const { isAdmin } = useAuth();
  const { setManagedSiteId } = useSite();
  const toast = useToast();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const q = useQuery({
    queryKey: ['managed-site', siteId],
    queryFn: () => get<ManagedSite>(`managed-sites/${siteId}`),
    enabled: Number.isFinite(siteId),
  });
  const docs = useQuery({
    queryKey: ['documents', siteId],
    queryFn: () => get<{ id: number; title: string; category: string }[]>('manual/documents', { managed_site_id: siteId }),
    enabled: Number.isFinite(siteId),
  });

  useEffect(() => {
    if (Number.isFinite(siteId)) setManagedSiteId(siteId);
  }, [siteId, setManagedSiteId]);

  const [form, setForm] = useState({ name: '', location: '', contact: '', status: 'planned' as ManagedSiteStatus });
  const [ctrl, setCtrl] = useState({
    host: '',
    port: 443,
    scheme: 'https' as 'https' | 'http',
    client_id: '',
    client_secret: '',
    verify_ssl: true,
    sync_interval: 'manual',
    connection_mode: 'local' as 'local' | 'cloud',
    cloud_region: 'aps',
    cloud_device_id: '',
    omadac_id: '',
  });
  const [orgs, setOrgs] = useState<CloudOrganization[]>([]);
  const [reviewStatus, setReviewStatus] = useState<ReviewStatus>('not_reviewed');
  const [reviewNotes, setReviewNotes] = useState('');
  const [test, setTest] = useState<Record<string, unknown> | null>(null);

  useEffect(() => {
    if (!q.data) return;
    setForm({
      name: q.data.name,
      location: q.data.location ?? '',
      contact: q.data.contact ?? '',
      status: q.data.status,
    });
    const c = q.data.controller;
    if (c) {
      const region = Object.entries(CLOUD_REGIONS).find(([, host]) => host === c.host)?.[0] ?? 'aps';
      setCtrl({
        host: c.host,
        port: c.port,
        scheme: c.scheme,
        client_id: c.client_id,
        client_secret: '',
        verify_ssl: c.verify_ssl,
        sync_interval: c.sync_interval,
        connection_mode: c.connection_mode ?? 'local',
        cloud_region: region,
        cloud_device_id: c.cloud_device_id ?? '',
        omadac_id: c.omadac_id ?? '',
      });
    }
    setReviewStatus(q.data.review_status);
    setReviewNotes(q.data.review_notes ?? '');
  }, [q.data]);

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ['managed-site', siteId] });
    void qc.invalidateQueries({ queryKey: ['managed-sites'] });
  };

  const saveSite = useMutation({
    mutationFn: () => put<ManagedSite>(`managed-sites/${siteId}`, form),
    onSuccess: () => {
      toast.success('Site saved.');
      invalidate();
    },
    onError: (e) => toast.error(e),
  });
  const saveCtrl = useMutation({
    mutationFn: () =>
      put<ControllerSettings>(`managed-sites/${siteId}/controller`, {
        ...ctrl,
        host: ctrl.connection_mode === 'cloud' ? CLOUD_REGIONS[ctrl.cloud_region] : ctrl.host,
        port: ctrl.connection_mode === 'cloud' ? 443 : ctrl.port,
        scheme: ctrl.connection_mode === 'cloud' ? 'https' : ctrl.scheme,
        client_secret: ctrl.client_secret || null,
        omadac_id: ctrl.omadac_id || q.data?.controller?.omadac_id || '',
        cloud_device_id: ctrl.cloud_device_id,
        connection_mode: ctrl.connection_mode,
        api_version: 'v1',
        site_ids: q.data?.controller?.site_ids ?? [],
        request_timeout: q.data?.controller?.request_timeout ?? 20,
        max_requests_per_second: ctrl.connection_mode === 'cloud' ? 1.5 : (q.data?.controller?.max_requests_per_second ?? 5),
        snapshot_retention: q.data?.controller?.snapshot_retention ?? 200,
        verify_ssl: ctrl.connection_mode === 'cloud' ? true : ctrl.verify_ssl,
      }),
    onSuccess: () => {
      toast.success('Controller settings saved.');
      invalidate();
    },
    onError: (e) => toast.error(e),
  });
  const discoverM = useMutation({
    mutationFn: () =>
      post<{ items: CloudOrganization[] }>('managed-sites/cloud/organizations', {
        region: ctrl.cloud_region,
        api_key: ctrl.client_secret || null,
        site_id: siteId,
      }),
    onSuccess: (r) => {
      setOrgs(r.items);
      const match = r.items.find((o) => o.name === q.data?.name) ?? r.items[0];
      if (match?.omadac_id && match.device_id) {
        setCtrl((c) => ({ ...c, omadac_id: match.omadac_id ?? '', cloud_device_id: match.device_id ?? '' }));
      }
    },
    onError: (e) => toast.error(e),
  });
  const testM = useMutation({
    mutationFn: () => post<Record<string, unknown>>(`managed-sites/${siteId}/controller/test`),
    onSuccess: (r) => setTest(r),
    onError: (e) => setTest({ ok: false, error: e instanceof Error ? e.message : String(e) }),
  });
  const syncM = useMutation({
    mutationFn: () => post(`managed-sites/${siteId}/sync`),
    onSuccess: () => {
      toast.notify('Synchronization started');
      void qc.invalidateQueries({ queryKey: ['sync-status'] });
    },
    onError: (e) => toast.error(e),
  });
  const saveReview = useMutation({
    mutationFn: () => put(`managed-sites/${siteId}/review`, { review_status: reviewStatus, review_notes: reviewNotes }),
    onSuccess: () => {
      toast.success('Review saved.');
      invalidate();
    },
    onError: (e) => toast.error(e),
  });
  const checkM = useMutation({
    mutationFn: ({ key, done }: { key: string; done: boolean }) =>
      put(`managed-sites/${siteId}/checklist/${key}`, { done }),
    onSuccess: () => invalidate(),
    onError: (e) => toast.error(e),
  });
  const backups = useQuery({
    queryKey: ['site-controller-backups', siteId],
    queryFn: () => get<{ folder: string; site_folder: string; items: { filename: string; path: string; size: number; saved_at: string }[] }>(`managed-sites/${siteId}/controller-backups`),
    enabled: Number.isFinite(siteId) && isAdmin,
  });
  const [backingUp, setBackingUp] = useState(false);
  const [removing, setRemoving] = useState(false);
  const remove = useMutation({
    mutationFn: () => del<{ ok: boolean; default: number | null }>(`managed-sites/${siteId}`, undefined, { confirm: 'DELETE' }),
    onSuccess: (result) => {
      toast.success('Site removed from this app. Omada Cloud was not changed.');
      setRemoving(false);
      void qc.invalidateQueries({ queryKey: ['managed-sites'] });
      if (result.default) setManagedSiteId(result.default);
      navigate('/sites');
    },
    onError: (e) => toast.error(e),
  });
  const runBackup = async () => {
    setBackingUp(true);
    try {
      const result = await downloadFile(`managed-sites/${siteId}/controller-backup`, undefined, 'site-backup.cfg', 'POST');
      toast.success(result.savedPath ? `Backup saved to ${result.savedPath}` : 'Backup downloaded.');
      void qc.invalidateQueries({ queryKey: ['site-controller-backups', siteId] });
    } catch (e) {
      toast.error(e);
    } finally {
      setBackingUp(false);
    }
  };

  if (q.isLoading) return <Spinner />;
  if (q.error || !q.data) return <ErrorBox error={q.error} />;
  const site = q.data;

  return (
    <div className="space-y-4">
      <PageHeader
        title={site.name}
        subtitle="Site record, controller connection and review"
        actions={
          <>
            <Link to="/sites" className="btn-secondary">
              All sites
            </Link>
            {isAdmin && (
              <button className="btn-danger" onClick={() => setRemoving(true)}>
                <Trash2 className="h-4 w-4" /> Remove site
              </button>
            )}
          </>
        }
      />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Site record" className="lg:col-span-2" icon={<Building2 className="h-4 w-4 text-slate-500" />}>
          <form
            className="grid gap-3 sm:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              saveSite.mutate();
            }}
          >
            <Field label="Name">
              <input className="input" value={form.name} disabled={!isAdmin} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </Field>
            <Field label="Status">
              <select className="input" value={form.status} disabled={!isAdmin} onChange={(e) => setForm({ ...form, status: e.target.value as ManagedSiteStatus })}>
                <option value="planned">Planned</option>
                <option value="deploying">Deploying</option>
                <option value="live">Live</option>
                <option value="archived">Archived</option>
              </select>
            </Field>
            <Field label="Location">
              <input className="input" value={form.location} disabled={!isAdmin} onChange={(e) => setForm({ ...form, location: e.target.value })} />
            </Field>
            <Field label="Contact">
              <input className="input" value={form.contact} disabled={!isAdmin} onChange={(e) => setForm({ ...form, contact: e.target.value })} />
            </Field>
            {isAdmin && (
              <div className="sm:col-span-2">
                <button className="btn-primary" disabled={saveSite.isPending}>
                  <Save className="h-4 w-4" /> Save site
                </button>
              </div>
            )}
          </form>
        </Card>
        <Card title="Summary">
          <KeyValue
            cols={1}
            items={[
              { label: 'Devices', value: site.device_count },
              { label: 'Controller', value: site.configured ? site.host || 'Configured' : 'Not configured' },
              { label: 'Last sync', value: site.last_sync_at ? fmtDate(site.last_sync_at) : 'Never' },
              { label: 'Review', value: humanize(site.review_status) },
            ]}
          />
        </Card>
      </div>

      <Card title="Controller connection" icon={<Plug className="h-4 w-4 text-slate-500" />}>
        <form
          className="grid gap-3 sm:grid-cols-2"
          onSubmit={(e) => {
            e.preventDefault();
            saveCtrl.mutate();
          }}
        >
          <Field label="Connection">
            <select className="input" value={ctrl.connection_mode} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, connection_mode: e.target.value as 'local' | 'cloud' })}>
              <option value="local">Local controller</option>
              <option value="cloud">Omada Cloud Access</option>
            </select>
          </Field>
          {ctrl.connection_mode === 'cloud' ? (
            <>
              <Field label="Cloud region">
                <select className="input" value={ctrl.cloud_region} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, cloud_region: e.target.value })}>
                  <option value="aps">Asia-Pacific (aps1)</option>
                  <option value="euw">Europe (euw1)</option>
                  <option value="use">United States (use1)</option>
                </select>
              </Field>
              <Field label="API key" hint={site.controller?.client_secret_set ? 'Leave empty to keep the stored key.' : 'Stored encrypted, never displayed again.'}>
                <input className="input font-mono" type="password" value={ctrl.client_secret} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, client_secret: e.target.value })} />
              </Field>
              <Field label="Organization">
                <select
                  className="input"
                  value={ctrl.cloud_device_id}
                  disabled={!isAdmin}
                  onChange={(e) => {
                    const org = orgs.find((o) => o.device_id === e.target.value);
                    setCtrl({ ...ctrl, cloud_device_id: e.target.value, omadac_id: org?.omadac_id ?? ctrl.omadac_id });
                  }}
                >
                  <option value="">{ctrl.cloud_device_id ? `Saved organization (${ctrl.omadac_id || 'unknown'})` : 'Discover organizations first'}</option>
                  {orgs.map((o) => (
                    <option key={o.device_id ?? o.omadac_id ?? o.name ?? ''} value={o.device_id ?? ''}>
                      {o.name || o.omadac_id} {o.online === false ? '(offline)' : ''} {o.version ? `· ${o.version}` : ''}
                    </option>
                  ))}
                </select>
              </Field>
            </>
          ) : (
            <>
              <Field label="Host / IP">
                <input className="input" value={ctrl.host} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, host: e.target.value })} />
              </Field>
              <Field label="Port">
                <input className="input" type="number" value={ctrl.port} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, port: Number(e.target.value) })} />
              </Field>
              <Field label="Scheme">
                <select className="input" value={ctrl.scheme} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, scheme: e.target.value as 'https' | 'http' })}>
                  <option value="https">https</option>
                  <option value="http">http</option>
                </select>
              </Field>
              <Field label="Client ID">
                <input className="input font-mono" value={ctrl.client_id} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, client_id: e.target.value })} />
              </Field>
              <Field label="Client secret" hint={site.controller?.client_secret_set ? 'Leave empty to keep the stored secret.' : undefined}>
                <input className="input font-mono" type="password" value={ctrl.client_secret} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, client_secret: e.target.value })} />
              </Field>
            </>
          )}
          <Field label="Sync interval">
            <select className="input" value={ctrl.sync_interval} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, sync_interval: e.target.value })}>
              <option value="manual">Manual only</option>
              <option value="5m">Every 5 minutes</option>
              <option value="15m">Every 15 minutes</option>
              <option value="1h">Every hour</option>
              <option value="1d">Daily</option>
            </select>
          </Field>
          {ctrl.connection_mode !== 'cloud' && (
            <label className="flex items-center gap-2 text-sm sm:col-span-2">
              <input type="checkbox" checked={ctrl.verify_ssl} disabled={!isAdmin} onChange={(e) => setCtrl({ ...ctrl, verify_ssl: e.target.checked })} />
              Verify TLS certificate
            </label>
          )}
          {isAdmin && (
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              {ctrl.connection_mode === 'cloud' && (
                <button type="button" className="btn-secondary" disabled={discoverM.isPending} onClick={() => discoverM.mutate()}>
                  Discover organizations
                </button>
              )}
              <button className="btn-primary" disabled={saveCtrl.isPending}>
                <Save className="h-4 w-4" /> Save connection
              </button>
              <button type="button" className="btn-secondary" disabled={testM.isPending} onClick={() => testM.mutate()}>
                <Plug className="h-4 w-4" /> Test connection
              </button>
              <button type="button" className="btn-secondary" disabled={syncM.isPending} onClick={() => syncM.mutate()}>
                <RefreshCw className="h-4 w-4" /> Sync this site
              </button>
            </div>
          )}
        </form>
        {test && (
          <p className={`mt-3 text-sm ${test.ok ? 'text-emerald-700' : 'text-red-600'}`}>
            {test.ok ? 'Connection successful' : String(test.error || 'Connection failed')}
          </p>
        )}
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Review" icon={<ClipboardCheck className="h-4 w-4 text-slate-500" />}>
          <div className="space-y-3">
            <Field label="Review status">
              <select className="input" value={reviewStatus} disabled={!isAdmin} onChange={(e) => setReviewStatus(e.target.value as ReviewStatus)}>
                <option value="not_reviewed">Not reviewed</option>
                <option value="in_review">In review</option>
                <option value="approved">Approved</option>
                <option value="needs_changes">Needs changes</option>
              </select>
            </Field>
            <Field label="Review notes">
              <textarea className="input min-h-24" value={reviewNotes} disabled={!isAdmin} onChange={(e) => setReviewNotes(e.target.value)} />
            </Field>
            {site.reviewed_by && (
              <p className="text-xs text-slate-500">
                Last reviewed by {site.reviewed_by}
                {site.reviewed_at ? ` · ${fmtDate(site.reviewed_at)}` : ''}
              </p>
            )}
            {isAdmin && (
              <button className="btn-primary" onClick={() => saveReview.mutate()} disabled={saveReview.isPending}>
                <CheckCircle2 className="h-4 w-4" /> Save review
              </button>
            )}
          </div>
        </Card>
        <Card title="Deployment checklist">
          <ul className="space-y-2">
            {(site.checklist ?? []).map((item) => (
              <li key={item.item_key} className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={item.done}
                  disabled={!isAdmin || checkM.isPending}
                  onChange={(e) => checkM.mutate({ key: item.item_key, done: e.target.checked })}
                />
                <span>{CHECKLIST_LABELS[item.item_key] ?? humanize(item.item_key)}</span>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      {isAdmin && (
        <Card title="Controller backup" icon={<Download className="h-4 w-4 text-slate-500" />}>
          <p className="mb-3 text-sm text-slate-500">
            One click creates a controller backup for this site, saves it in this site’s folder, and downloads the file.
            Backup files contain Wi-Fi keys and other secrets. Keep them private.
          </p>
          <p className="mb-3 text-sm">
            Save folder: <span className="font-mono text-xs">{backups.data?.site_folder || 'Loading…'}</span>
          </p>
          <button className="btn-primary" disabled={backingUp || !site.configured} onClick={() => void runBackup()}>
            <Download className="h-4 w-4" /> {backingUp ? 'Creating backup…' : 'Backup this site'}
          </button>
          {(backups.data?.items ?? []).length > 0 && (
            <ul className="mt-4 space-y-1 text-sm">
              {backups.data?.items.map((item) => (
                <li key={item.filename} className="flex flex-wrap items-center justify-between gap-2">
                  <span>
                    {item.filename}
                    <span className="ml-2 text-xs text-slate-500">{fmtDate(item.saved_at)}</span>
                  </span>
                  <button
                    className="btn-ghost py-0.5 text-xs"
                    onClick={() => downloadFile(`managed-sites/${siteId}/controller-backups/${item.filename}`, undefined, item.filename).catch((e: unknown) => toast.error(e))}
                  >
                    Download again
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}

      <Card title="Site documentation">
        {(docs.data ?? []).length === 0 ? (
          <p className="text-sm text-slate-500">No documents recorded for this site yet.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {(docs.data ?? []).map((d) => (
              <li key={d.id}>
                <Link className="link" to={`/documentation/${d.id}`}>
                  {d.title}
                </Link>
                <span className="ml-2 text-xs text-slate-500">{humanize(d.category)}</span>
              </li>
            ))}
          </ul>
        )}
        <Link to="/documentation" className="link mt-3 inline-block text-sm">
          Open documentation
        </Link>
      </Card>
      <DeleteSiteDialog
        site={site}
        open={removing}
        busy={remove.isPending}
        onCancel={() => setRemoving(false)}
        onConfirm={() => remove.mutate()}
      />
    </div>
  );
}
