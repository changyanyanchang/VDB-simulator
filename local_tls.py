"""TLS listener and short-lived, machine-local test certificate generation."""

import argparse
import os
import shutil
import ssl
import subprocess
import tempfile
from pathlib import Path


def configure_https(api, cert, key):
    """Wrap only the business listener. The workstation helper remains HTTP."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    api.tls_context = context


def find_openssl():
    configured = os.environ.get("PALEO_VDB_SIM_OPENSSL")
    if configured:
        binary = Path(configured)
        if not binary.is_absolute() or not binary.is_file():
            raise ValueError("PALEO_VDB_SIM_OPENSSL must name an existing OpenSSL executable by its absolute path")
        return str(binary)
    binary = shutil.which("openssl")
    if not binary and os.name == "nt":
        candidate = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/usr/bin/openssl.exe"
        if candidate.is_file():
            binary = str(candidate)
    if not binary:
        raise RuntimeError("OpenSSL is required to generate a local certificate")
    return binary


def generate(output, mode):
    """Create a new directory containing only the serving key, chain and trust anchor."""
    if mode not in ("self-signed", "chain"):
        raise ValueError("Unknown test certificate mode")
    binary = find_openssl()
    output = Path(output).absolute()
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        work = Path(temporary)

        def run(*args):
            subprocess.run([binary, *args], cwd=work, check=True, capture_output=True)

        def request(stem):
            run("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", stem + ".key",
                "-out", stem + ".csr", "-subj", "/CN=VDB synthetic " + stem)

        config = work / "extensions.cnf"
        config.write_text(
            "[root]\nbasicConstraints=critical,CA:TRUE,pathlen:1\nkeyUsage=critical,keyCertSign,cRLSign\n"
            "subjectKeyIdentifier=hash\n"
            "[issuer]\nbasicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\n"
            "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n"
            "[development]\nbasicConstraints=critical,CA:TRUE,pathlen:0\n"
            "keyUsage=critical,keyCertSign,cRLSign,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1,DNS:localhost\n"
            "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n"
            "[server]\nbasicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1,DNS:localhost\n"
            "subjectKeyIdentifier=hash\n", encoding="ascii")

        def issue(stem, signer, section):
            args = ["-signkey", stem + ".key"] if signer == stem else [
                "-CA", signer + ".crt", "-CAkey", signer + ".key", "-CAcreateserial"]
            run("x509", "-req", "-in", stem + ".csr", *args, "-days", "30", "-sha256",
                "-extfile", config.name, "-extensions", section, "-out", stem + ".crt")

        request("server")
        if mode == "chain":
            request("root")
            issue("root", "root", "root")
            request("issuer")
            issue("issuer", "root", "issuer")
            issue("server", "issuer", "server")
            trust = "root.crt"
            chain = ["server.crt", "issuer.crt"]
        else:
            issue("server", "server", "development")
            trust = "server.crt"
            chain = ["server.crt"]
        prepared = work / "ready"
        prepared.mkdir(mode=0o700)
        shutil.copy2(work / "server.key", prepared / "server.key")
        shutil.copy2(work / trust, prepared / "trust.crt")
        (prepared / "server.pem").write_bytes(b"".join((work / item).read_bytes() for item in chain))
        if mode == "chain":
            shutil.copy2(work / "issuer.crt", prepared / "issuer.crt")
        prepared.rename(output)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Generate a loopback-only synthetic certificate for local VDB testing.")
    cli.add_argument("output", type=Path, help="new directory outside the checkout")
    cli.add_argument("--mode", choices=("self-signed", "chain"), required=True)
    arguments = cli.parse_args()
    generate(arguments.output, arguments.mode)
