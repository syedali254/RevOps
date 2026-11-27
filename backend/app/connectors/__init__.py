"""Connectors package — unified discovery & enrichment source adapters."""

from .ats_jobs import UniversalATSConnector, get_ats_jobs_connector
from .base import (
    BaseConnector,
    CandidateCompany,
    ConnectorResult,
    ConnectorRole,
    ConnectorStatus,
    DiscoveryQuery,
    EnrichmentQuery,
    get_connector_status,
    is_configured,
)
from .brave_search import BraveSearchConnector, get_brave_connector
from .dns_tech import DNSTechConnector, get_dns_tech_connector
from .exa import ExaSearchConnector, get_exa_connector
from .gleif import GLEIFConnector, get_gleif_connector
from .gnews import GNewsConnector, get_gnews_connector
from .google_news import GoogleNewsRSSConnector, get_google_news_connector
from .greenhouse import GreenhouseConnector, get_greenhouse_connector
from .hn_hiring import HNHiringConnector, get_hn_connector
from .job_feeds import (
    ArbeitnowConnector,
    RemotiveConnector,
    get_arbeitnow_connector,
    get_remotive_connector,
)
from .opencorporates import OpenCorporatesConnector, get_opencorporates_connector
from .remoteok import RemoteOKConnector, get_remoteok_connector
from .sec import SECEdgarConnector, get_sec_connector
from .tavily import TavilySearchConnector, get_tavily_connector
from .website import CompanyWebsiteConnector, get_website_connector
from .wikidata import WikidataConnector, get_wikidata_connector
from .yc import YCDirectoryConnector, get_yc_connector
from .yc_oss import YCOSSConnector, get_yc_oss_connector

__all__ = [
    "BaseConnector",
    "CandidateCompany",
    "ConnectorResult",
    "ConnectorRole",
    "ConnectorStatus",
    "DiscoveryQuery",
    "EnrichmentQuery",
    "get_connector_status",
    "is_configured",
    "BraveSearchConnector",
    "get_brave_connector",
    "TavilySearchConnector",
    "get_tavily_connector",
    "ExaSearchConnector",
    "get_exa_connector",
    "CompanyWebsiteConnector",
    "get_website_connector",
    "DNSTechConnector",
    "get_dns_tech_connector",
    "UniversalATSConnector",
    "get_ats_jobs_connector",
    "GreenhouseConnector",
    "get_greenhouse_connector",
    "GNewsConnector",
    "get_gnews_connector",
    "GoogleNewsRSSConnector",
    "get_google_news_connector",
    "GLEIFConnector",
    "get_gleif_connector",
    "SECEdgarConnector",
    "get_sec_connector",
    "OpenCorporatesConnector",
    "get_opencorporates_connector",
    "YCDirectoryConnector",
    "get_yc_connector",
    "YCOSSConnector",
    "get_yc_oss_connector",
    "WikidataConnector",
    "get_wikidata_connector",
    "RemoteOKConnector",
    "get_remoteok_connector",
    "RemotiveConnector",
    "get_remotive_connector",
    "ArbeitnowConnector",
    "get_arbeitnow_connector",
    "HNHiringConnector",
    "get_hn_connector",
]
