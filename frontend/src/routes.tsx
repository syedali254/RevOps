import { Link, Route, Routes } from 'react-router-dom';

import { AppShell } from './components/AppShell';
import { Button, EmptyState, PageHeader } from './components/ui';
import { CampaignsPage } from './pages/CampaignsPage';
import { CompaniesPage } from './pages/CompaniesPage';
import { CompanyDetailPage } from './pages/CompanyDetailPage';
import { ComplianceAuditPage } from './pages/ComplianceAuditPage';
import { DiscoveryRunDetailPage } from './pages/DiscoveryRunDetailPage';
import { LandingPage } from './pages/LandingPage';
import { OverviewPage } from './pages/OverviewPage';
import { ReviewQueuePage } from './pages/ReviewQueuePage';
import { RunDetailPage } from './pages/RunDetailPage';
import { RunsPage } from './pages/RunsPage';

function NotFoundPage() {
  return (
    <>
      <PageHeader title="Page not found" />
      <EmptyState
        title="That screen does not exist"
        description="The requested page could not be found."
        action={
          <Link to="/overview">
            <Button variant="primary">Back to overview</Button>
          </Link>
        }
      />
    </>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route index element={<LandingPage />} />
      <Route element={<AppShell />}>
        <Route path="overview" element={<OverviewPage />} />
        <Route path="campaigns" element={<CampaignsPage />} />
        <Route path="campaigns/:campaignId/companies" element={<CompaniesPage />} />
        <Route path="campaigns/:campaignId/companies/:companyId" element={<CompanyDetailPage />} />
        <Route path="leads" element={<CompaniesPage />} />
        <Route path="caller/:companyId" element={<CompanyDetailPage />} />
        <Route path="review" element={<ReviewQueuePage />} />
        <Route path="review/:companyId" element={<CompanyDetailPage />} />
        <Route path="runs" element={<RunsPage />} />
        <Route path="runs/:runId" element={<RunDetailPage />} />
        <Route path="discovery/:runId" element={<DiscoveryRunDetailPage />} />
        <Route path="compliance" element={<ComplianceAuditPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
