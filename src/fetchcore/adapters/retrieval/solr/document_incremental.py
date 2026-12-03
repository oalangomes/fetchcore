"""Compatibility entry point for document-aware Solr synchronization."""

from __future__ import annotations

from fetchcore.adapters.retrieval.solr.incremental import GitAwareSolrSynchronizer


class DocumentAwareGitSolrSynchronizer(GitAwareSolrSynchronizer):
    """Use the canonical delta coordinator's document-source safety policy."""
