"""
Generate a self-signed TLS certificate for local HTTPS use.
Run once; cert.pem and key.pem are reused on subsequent server starts.
"""
import datetime
import ipaddress
import socket
import pathlib

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


CERT_FILE = pathlib.Path("cert.pem")
KEY_FILE  = pathlib.Path("key.pem")


def _local_ips() -> list:
    ips = ["127.0.0.1"]
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None):
            addr = info[4][0]
            if ":" not in addr:  # skip IPv6
                ips.append(addr)
    except Exception:
        pass
    return list(dict.fromkeys(ips))  # deduplicate, preserve order


def generate():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    local_ips = _local_ips()
    san_entries = [x509.DNSName("localhost")]
    for ip in local_ips:
        try:
            san_entries.append(x509.IPAddress(ipaddress.IPv4Address(ip)))
        except Exception:
            pass

    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "petrolprice-local"),
    ])

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.datetime.now(datetime.timezone.utc))
        .not_valid_after(datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .sign(key, hashes.SHA256())
    )

    KEY_FILE.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    CERT_FILE.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

    print(f"Certificate generated (valid 10 years)")
    print(f"Covers IPs: {', '.join(local_ips)}")
    print(f"Saved: {CERT_FILE}, {KEY_FILE}")


if __name__ == "__main__":
    generate()
