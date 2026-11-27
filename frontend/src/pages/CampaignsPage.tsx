import { useState, type FormEvent } from 'react';
import {
  ArrowRight,
  Building2,
  Play,
  Plus,
  Rocket,
  SlidersHorizontal,
  Sparkles,
  Target,
  X,
} from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';

import {
  Badge,
  Button,
  EmptyState,
  ErrorState,
  Field,
  LoadingState,
  PageHeader,
  Panel,
  StatusPill,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  inputClass,
} from '../components/ui';
import { useAsync } from '../hooks/useAsync';
import { api } from '../lib/api';
import { formatDate, summarizeSettings } from '../lib/format';
import type { CampaignSettings } from '../lib/types';

function splitCsv(value: string): string[] {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
}

export function CampaignsPage() {
  const navigate = useNavigate();
  const { data: campaigns, loading, error, reload } = useAsync(() => api.listCampaigns(), []);
  const { data: presets } = useAsync(() => api.listPresets(), []);

  const [showCustomForm, setShowCustomForm] = useState(false);
  const [name, setName] = useState('');
  const [countries, setCountries] = useState('United States');
  const [sectors, setSectors] = useState('B2B SaaS, developer tools, cloud infrastructure');
  const [empMin, setEmpMin] = useState('20');
  const [empMax, setEmpMax] = useState('250');
  const [titles, setTitles] = useState('CTO, VP Engineering, Founder');
  const [valueProp, setValueProp] = useState('');
  const [campaignGoal, setCampaignGoal] = useState('Book a 15-minute discovery walkthrough');
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const [launchingPresetId, setLaunchingPresetId] = useState<string | null>(null);
  const [launchingCampaignId, setLaunchingCampaignId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function handleLaunchPreset(presetId: string) {
    const preset = (presets ?? []).find((p) => p.id === presetId);
    if (!preset) return;
    setLaunchingPresetId(presetId);
    setActionError(null);
    try {
      const created = await api.createCampaign({
        name: preset.campaign_name,
        settings: preset.settings,
      });
      const launched = await api.launchCampaignPipeline(created.id, 8, true);
      navigate(`/campaigns/${created.id}/companies?runId=${launched.id}`);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to launch preset');
      setLaunchingPresetId(null);
    }
  }

  async function handleRunCampaign(campaignId: number) {
    setLaunchingCampaignId(campaignId);
    setActionError(null);
    try {
      const launched = await api.launchCampaignPipeline(campaignId, 8, true);
      navigate(`/campaigns/${campaignId}/companies?runId=${launched.id}`);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to run campaign pipeline');
      setLaunchingCampaignId(null);
    }
  }

  async function handleCreateCustom(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) {
      setFormError('Campaign name is required.');
      return;
    }
    setSubmitting(true);
    setFormError(null);
    try {
      const settings: CampaignSettings = {
        countries: splitCsv(countries),
        sectors: splitCsv(sectors),
        employee_min: empMin ? Number(empMin) : null,
        employee_max: empMax ? Number(empMax) : null,
        target_titles: splitCsv(titles),
        exclusions: [],
        require_domain: true,
        value_proposition: valueProp.trim() || undefined,
        campaign_goal: campaignGoal.trim() || undefined,
      };
      const created = await api.createCampaign({ name: name.trim(), settings });
      setName('');
      setValueProp('');
      setShowCustomForm(false);
      reload();
      // Optionally start pipeline immediately? Let user see it or click Launch.
      void created;
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Failed to create campaign.');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Campaigns & ICP Presets"
        description="Launch any 1-click industry preset for live discovery + enrichment + Groq AI briefs, or define a custom target profile."
        actions={
          <Button
            variant={showCustomForm ? 'secondary' : 'primary'}
            size="sm"
            onClick={() => setShowCustomForm((v) => !v)}
          >
            {showCustomForm ? (
              <>
                <X className="h-3.5 w-3.5" /> Close builder
              </>
            ) : (
              <>
                <Plus className="h-3.5 w-3.5" /> Custom ICP campaign
              </>
            )}
          </Button>
        }
      />

      {actionError ? <ErrorState message={actionError} /> : null}

      {/* Custom ICP Builder Drawer/Card */}
      {showCustomForm ? (
        <Panel
          title="Create Custom ICP Campaign"
          description="Define your target accounts, headcount, buyer titles, and value proposition."
        >
          <form onSubmit={(e) => void handleCreateCustom(e)} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Campaign name" htmlFor="camp-name" required>
                <input
                  id="camp-name"
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. US Series A FinTech Engineering Teams"
                  className={inputClass}
                />
              </Field>
              <Field label="Target countries (comma separated)" htmlFor="camp-countries">
                <input
                  id="camp-countries"
                  type="text"
                  value={countries}
                  onChange={(e) => setCountries(e.target.value)}
                  className={inputClass}
                />
              </Field>
              <Field label="Sectors / keywords" htmlFor="camp-sectors">
                <input
                  id="camp-sectors"
                  type="text"
                  value={sectors}
                  onChange={(e) => setSectors(e.target.value)}
                  className={inputClass}
                />
              </Field>
              <Field label="Target buyer titles" htmlFor="camp-titles">
                <input
                  id="camp-titles"
                  type="text"
                  value={titles}
                  onChange={(e) => setTitles(e.target.value)}
                  className={inputClass}
                />
              </Field>
              <div className="grid grid-cols-2 gap-3">
                <Field label="Min employees" htmlFor="camp-min">
                  <input
                    id="camp-min"
                    type="number"
                    value={empMin}
                    onChange={(e) => setEmpMin(e.target.value)}
                    className={inputClass}
                  />
                </Field>
                <Field label="Max employees" htmlFor="camp-max">
                  <input
                    id="camp-max"
                    type="number"
                    value={empMax}
                    onChange={(e) => setEmpMax(e.target.value)}
                    className={inputClass}
                  />
                </Field>
              </div>
              <Field label="Outreach call-to-action" htmlFor="camp-goal">
                <input
                  id="camp-goal"
                  type="text"
                  value={campaignGoal}
                  onChange={(e) => setCampaignGoal(e.target.value)}
                  className={inputClass}
                />
              </Field>
            </div>

            <Field
              label="Value proposition"
              htmlFor="camp-vp"
              hint="Used by the AI researcher to anchor pain hypotheses and drafts to your offer."
            >
              <textarea
                id="camp-vp"
                rows={2}
                value={valueProp}
                onChange={(e) => setValueProp(e.target.value)}
                placeholder="e.g. We help Series A-C SaaS teams cut cloud spend by 30% and eliminate CI/CD bottlenecks."
                className="block w-full rounded-lg border border-line-strong bg-surface p-2.5 text-[13px] text-ink placeholder:text-ink-subtle focus:border-accent-600 focus:outline-none focus:ring-2 focus:ring-accent-600/15"
              />
            </Field>

            {formError ? (
              <p className="text-xs font-medium text-danger" role="alert">
                {formError}
              </p>
            ) : null}

            <div className="flex items-center justify-end gap-2">
              <Button variant="ghost" size="sm" onClick={() => setShowCustomForm(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" size="sm" loading={submitting}>
                <SlidersHorizontal className="h-3.5 w-3.5" />
                Save campaign
              </Button>
            </div>
          </form>
        </Panel>
      ) : null}

      {/* 1-Click Industry ICP Presets */}
      {presets && presets.length > 0 ? (
        <section>
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-accent-600" />
              <h2 className="text-sm font-bold text-ink">1-Click Industry ICP Presets</h2>
            </div>
            <span className="text-xs text-ink-subtle">
              Creates campaign + runs live discovery, enrichment &amp; Groq AI briefs
            </span>
          </div>

          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {presets.map((preset) => {
              const busy = launchingPresetId === preset.id;
              return (
                <div
                  key={preset.id}
                  className="flex flex-col justify-between rounded-xl border border-line bg-surface p-5 shadow-xs transition-all hover:border-accent-200 hover:shadow-sm"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <Badge color="accent">{preset.settings.sectors?.[0] ?? 'B2B SaaS'}</Badge>
                      <span className="text-[11px] text-ink-subtle">
                        {preset.settings.employee_min ?? 10}–{preset.settings.employee_max ?? 500} emp
                      </span>
                    </div>
                    <h3 className="mt-3 text-[15px] font-bold text-ink">{preset.label}</h3>
                    <p className="mt-1.5 text-xs leading-relaxed text-ink-muted">
                      {preset.tagline}
                    </p>
                  </div>

                  <div className="mt-4 flex items-center justify-between border-t border-line pt-3.5">
                    <span className="truncate text-[11px] text-ink-subtle">
                      {(preset.settings.countries ?? []).join(', ')}
                    </span>
                    <Button
                      variant="primary"
                      size="sm"
                      loading={busy}
                      disabled={launchingPresetId !== null && !busy}
                      onClick={() => void handleLaunchPreset(preset.id)}
                    >
                      <Rocket className="h-3.5 w-3.5" />
                      Launch live
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      ) : null}

      {/* Existing Campaigns List */}
      <Panel
        title="Active & Saved Campaigns"
        description="View discovered accounts or launch a fresh live enrichment pass on any campaign."
        noPadding
      >
        {loading ? (
          <div className="p-6">
            <LoadingState label="Loading campaigns…" />
          </div>
        ) : error ? (
          <div className="p-6">
            <ErrorState message={error} onRetry={reload} />
          </div>
        ) : !campaigns || campaigns.length === 0 ? (
          <div className="p-6">
            <EmptyState
              icon={<Target className="h-5 w-5" />}
              title="No campaigns yet"
              description="Define an ideal customer profile or launch any 1-click preset above to begin discovering verified B2B accounts."
              action={
                <Button variant="primary" onClick={() => setShowCustomForm(true)}>
                  Create the first campaign
                </Button>
              }
            />
          </div>
        ) : (
          <Table caption="Campaigns">
            <TableHeader>
              <TableRow>
                <TableHead>Campaign &amp; ICP Target</TableHead>
                <TableHead>Status</TableHead>
                <TableHead align="right">Accounts</TableHead>
                <TableHead align="right">Created</TableHead>
                <TableHead align="right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {campaigns.map((camp) => {
                const busy = launchingCampaignId === camp.id;
                return (
                  <TableRow key={camp.id}>
                    <TableCell>
                      <Link
                        to={`/campaigns/${camp.id}/companies`}
                        className="font-semibold text-ink hover:text-accent-600"
                      >
                        {camp.name}
                      </Link>
                      <p className="mt-0.5 text-xs text-ink-subtle">
                        {summarizeSettings(camp.settings)}
                      </p>
                    </TableCell>
                    <TableCell>
                      <StatusPill status={camp.status} />
                    </TableCell>
                    <TableCell align="right">
                      <span className="inline-flex items-center gap-1 font-mono text-xs font-semibold text-ink">
                        <Building2 className="h-3.5 w-3.5 text-ink-subtle" />
                        {camp.company_count}
                      </span>
                    </TableCell>
                    <TableCell align="right">
                      <span className="text-xs text-ink-subtle">{formatDate(camp.created_at)}</span>
                    </TableCell>
                    <TableCell align="right">
                      <div className="inline-flex items-center gap-2">
                        <Button
                          variant="secondary"
                          size="sm"
                          loading={busy}
                          disabled={launchingCampaignId !== null && !busy}
                          onClick={() => void handleRunCampaign(camp.id)}
                        >
                          <Play className="h-3.5 w-3.5" />
                          Run pipeline
                        </Button>
                        <Link to={`/campaigns/${camp.id}/companies`}>
                          <Button variant="ghost" size="sm">
                            Leads
                            <ArrowRight className="h-3.5 w-3.5" />
                          </Button>
                        </Link>
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </Panel>
    </div>
  );
}
