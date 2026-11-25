"""RLA local manifest, CSL JSON, and Zotero local import package.

This package implements the offline synthetic manifest audit CLI, the offline
CSL JSON report for one explicitly selected local export, an offline review
sheet or derived note for one selected export record and existing attachment
packages (with a read-only comparison mode), a read-only loopback adapter for
the Zotero 10 Local API, the attachment import gateway that copies one
selected local attachment into a new RLA output directory, the P2
recoverable intake workspace, the P3 offline paper-text plan, submit, and
verify CLI, and the P4 offline research evidence review report and verify
CLI. The adapter talks only to 127.0.0.1 when a caller selects it; it does
not discover a default library or cloud service. The development version is
declared in pyproject.toml.
"""

__version__ = "0.0.0.dev12"
