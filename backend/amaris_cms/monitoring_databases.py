"""Trust Amazon's RDS certificates from this repository, so a rebuilt image can still verify the server."""

from pathlib import Path

# Amazon's public CA bundle for eu-north-1 (https://truststore.pki.rds.amazonaws.com). It holds no secrets.
RDS_CA_BUNDLE = Path(__file__).resolve().parent / "rds-eu-north-1-ca.crt"


def ca_file(configured=""):
    """The configured CA file when this image contains it, otherwise the bundled Amazon RDS one."""
    if configured and Path(configured).is_file():
        return configured
    return str(RDS_CA_BUNDLE)
