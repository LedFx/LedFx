"""The certificate that LedFx serves HTTPS with, from the user's own files."""

import asyncio
import hashlib
import logging
import os
import ssl
import stat

_LOGGER = logging.getLogger(__name__)

SECONDS_BETWEEN_LOOKS = 60

# OpenSSL's codes (X509_V_ERR_*) for a certificate out of its time.
_OUT_OF_ITS_TIME = {9: "is not valid yet", 10: "has expired"}

# How OpenSSL says that the key is of another certificate: the second when the two
# are of different kinds, such as RSA and EC.
_OF_ANOTHER_CERTIFICATE = ("KEY_VALUES_MISMATCH", "NO_CERTIFICATE_ASSIGNED")


class UnusableCertificate(Exception):
    """LedFx can't serve HTTPS with these files. Says why, for people."""


class ServedCertificate:
    """The certificate that new connections get: the newest in these files that LedFx
    can use. Raises UnusableCertificate if it can't use the first."""

    def __init__(self, chain_path: str, key_path: str) -> None:
        self._chain_path = chain_path
        self._key_path = key_path
        # The files as they were when LedFx last used them, or said what is wrong.
        self._dealt_with = self._digests()
        # The files as they were at the last look, if LedFx can't use them.
        self._unusable: tuple[bytes | None, bytes | None] | None = None
        self._newest = tls_context(chain_path, key_path)
        # Stays for as long as LedFx listens. A new certificate is never loaded into
        # it: OpenSSL would keep one of another kind (RSA, EC) beside the new one, and
        # serve nothing at all after a key that doesn't fit.
        self.listener_context = self._newest
        self.listener_context.sni_callback = self._hand_over

    def _hand_over(
        self, connection: ssl.SSLObject, _name: str | None, _listener: ssl.SSLContext
    ) -> None:
        """Called at the start of each connection, also of one that names no host."""
        connection.context = self._newest

    async def follow_files(self) -> None:
        """Use each new certificate, until cancelled."""
        while True:
            await asyncio.sleep(SECONDS_BETWEEN_LOOKS)
            await asyncio.to_thread(self.look_again)

    def look_again(self) -> None:
        """Use what is in the files now, if that is new. Reads them, so not for the
        loop."""
        digests = self._digests()
        if digests == self._dealt_with:
            return
        try:
            context = tls_context(self._chain_path, self._key_path)
        except (UnusableCertificate, OSError) as error:  # OSError: gone just now
            # Somebody may still be copying them, unless they were so a look ago.
            if digests == self._unusable:
                self._dealt_with = digests
                _LOGGER.warning(
                    "LedFx can't use the new certificate for HTTPS, and goes on with "
                    "the one it has: %s.",
                    error,
                )
            self._unusable = digests
            return
        self._newest = context
        self._dealt_with = digests
        _LOGGER.info("New HTTPS connections get the new certificate")
        self.warn_of_trouble()

    def warn_of_trouble(self) -> None:
        try:
            trouble = trouble_for_browsers(self._newest, self._chain_path)
        except Exception:
            # Only a courtesy: HTTPS works without it.
            _LOGGER.debug(
                "Could not check the certificate %s", self._chain_path, exc_info=True
            )
            return
        if trouble:
            _LOGGER.warning(
                "The certificate in %s %s. Once a new one is there, LedFx uses it "
                "without a restart.",
                self._chain_path,
                trouble,
            )

    def _digests(self) -> tuple[bytes | None, bytes | None]:
        """What tells whether the files have changed. Their times don't always: a copy
        can keep those of the original, and some disks count in steps of 2 seconds."""
        return _digest(self._chain_path), _digest(self._key_path)


def _digest(path: str) -> bytes | None:
    """None for a file that LedFx can't read."""
    try:
        with open(path, "rb") as file:
            return hashlib.file_digest(file, "sha256").digest()
    except OSError:
        return None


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
