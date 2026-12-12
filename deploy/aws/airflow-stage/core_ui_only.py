"""Start an isolated Airflow staging core-UI candidate, never a scheduler."""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

sys.path.insert(0,"/app/ops/shared_airflow")
from ecs_task import AIRFLOW, boot_environment, read_secrets, verify_metadata_role


def start():
    os.umask(0o077)
    source=read_secrets()
    verify_metadata_role(source)  # existing staging-only database scope checks
    exported=Path("/run/amaris-airflow-relay/local-ca.pem")
    assert exported.parent.is_dir() and not exported.is_symlink()
    with tempfile.TemporaryDirectory(prefix="amaris-airflow-ui-only-") as tmp:
        directory=Path(tmp)
        env=boot_environment(source,directory)
        assert env["AIRFLOW__API__BASE_URL"]=="https://localhost:8443/airflow"
        cert=directory/"local-ca.pem"
        key=directory/"local.key"
        assert cert.is_file() and key.is_file()
        data=cert.read_text()
        assert re.fullmatch(r"-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----\s*",data)
        assert "PRIVATE KEY" not in data
        output=exported.with_name("local-ca.pem.pending")
        output.write_text(data)
        output.chmod(0o644)
        output.replace(exported)
        # Core HTTP UI only. Do not start the execution API, a DAG processor,
        # migrations or a scheduler. Vaulted staging secret values are never logged.
        cli=[AIRFLOW,"api-server","--apps","core","--host","127.0.0.1","--port","8443","--workers","1",
             "--ssl-cert",str(cert),"--ssl-key",str(key)]
        process=subprocess.Popen(cli,env=env,start_new_session=True)
        signal.signal(signal.SIGTERM,lambda *_:process.terminate())
        signal.signal(signal.SIGINT,lambda *_:process.terminate())
        return process.wait()


if __name__=="__main__":
    try:
        raise SystemExit(start())
    except SystemExit:
        raise
    except Exception as error:
        print("Staging core UI preflight failed:",type(error).__name__,flush=True)
        raise SystemExit(1) from None
