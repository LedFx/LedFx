"""The certificate that LedFx serves HTTPS with, from the user's own files."""

import os
import ssl
import stat

# OpenSSL's codes (X509_V_ERR_*) for a certificate out of its time.
_OUT_OF_ITS_TIME = {9: "is not valid yet", 10: "has expired"}

# How OpenSSL says that the key is of another certificate: the second when the two
# are of different kinds, such as RSA and EC.
_OF_ANOTHER_CERTIFICATE = ("KEY_VALUES_MISMATCH", "NO_CERTIFICATE_ASSIGNED")


class UnusableCertificate(Exception):
    """LedFx can't serve HTTPS with these files. Says why, for people."""


def tls_context(chain_path: str, key_path: str) -> ssl.SSLContext:
    """What serves HTTPS with these files. Raises UnusableCertificate."""
    chain, key = os.path.basename(chain_path), os.path.basename(key_path)

    def no_password() -> str:
        # Without this, OpenSSL asks for it in the terminal, and LedFx waits.
        raise UnusableCertificate(
            f"{key} has a password. Save the key without one, as LedFx can't ask for it"
        )

    _check_readable(chain_path, key_path)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    try:
        context.load_cert_chain(chain_path, key_path, password=no_password)
    except ssl.SSLError as error:
        if error.reason in _OF_ANOTHER_CERTIFICATE:
            why = f"{key} is not the key of the first certificate in {chain}"
        elif error.reason is None:
            why = f"{chain} or {key} is no PEM file that LedFx can use: {error}"
        else:
            why = f"OpenSSL refuses {chain} or {key}: {error}"
        raise UnusableCertificate(why) from error
    return context


def _check_readable(*paths: str) -> None:
    missing: list[str] = []
    for path in paths:
        try:
            if not stat.S_ISREG(os.stat(path).st_mode):
                raise FileNotFoundError
            with open(path, "rb"):
                pass
        except FileNotFoundError:
            missing.append(os.path.basename(path))
        except OSError as error:
            raise UnusableCertificate(
                f"LedFx can't read {path}: {error.strerror}"
            ) from error
    if missing:
        raise UnusableCertificate(
            f"LedFx finds no {' and no '.join(missing)} in {os.path.dirname(paths[0])}, "
            "or only a link that leads nowhere"
        )


def trouble_for_browsers(server: ssl.SSLContext, chain_path: str) -> str | None:
    """What browsers will have against the certificate that server has from this
    file, or None.

    Python doesn't tell the dates of one's own certificate, so a client that trusts
    only this file connects to server, in memory."""
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.check_hostname = False
    client.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    client.load_verify_locations(chain_path)
    to_server, to_client = ssl.MemoryBIO(), ssl.MemoryBIO()
    client_side = client.wrap_bio(to_client, to_server)
    server_side = server.wrap_bio(to_server, to_client, server_side=True)
    try:
        for side in (client_side, server_side, client_side):
            try:
                side.do_handshake()
            except ssl.SSLWantReadError:
                pass  # it is the other side's turn
    except ssl.SSLCertVerificationError as error:
        if dates := _OUT_OF_ITS_TIME.get(error.verify_code):
            return f"{dates}, so browsers warn of LedFx's https page"
        return f"may not work in browsers: {error.verify_message}"
    except ssl.SSLError as error:
        return (
            f"may not work in browsers, as LedFx itself can't connect with it: {error}"
        )
    return None
