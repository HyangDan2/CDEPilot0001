"""HCP — HyperDimensional Connection Protocol (internal: HyangDan2 Colony Protocol).

Reference implementation core: protocol constants, manifest validation,
version/compatibility rules, package (de)serialisation and the packager.
Standard library only, so every part runs on a closed network without
installing anything.
"""

PROTOCOL_NAME = "HCP"
PROTOCOL_FULL_NAME = "HyperDimensional Connection Protocol"

# The protocol version this implementation writes, and every version it reads.
# Policy: backward compatible / forward incompatible. A reader accepts the
# versions listed here and rejects everything else (fail-closed).
PROTOCOL_VERSION = "1.1"
SUPPORTED_PROTOCOL_VERSIONS = ("1.0", "1.1")

PACKAGE_TYPES = ("initial", "patch", "module", "material")
PACKAGE_EXTENSION = ".hcp"
MANIFEST_NAME = "hcp-manifest.json"
PAYLOAD_PREFIX = "payload/"

__version__ = "0.1.0"
