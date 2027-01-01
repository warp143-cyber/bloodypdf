"""Create a detached PAdES signature in memory, without network or trust lookups."""

from datetime import datetime, timezone
from io import BytesIO

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from pyhanko.pdf_utils import generic
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import fields, signers


class CredentialError(ValueError):
    """The PKCS#12 identity cannot sign this document."""


class FormError(ValueError):
    """The document's form structure cannot take a signature field."""


def _load_signer(p12: bytes, password: bytes) -> signers.SimpleSigner:
    try:
        signer = signers.SimpleSigner.load_pkcs12_data(p12, (), passphrase=password)
        cert = x509.load_der_x509_certificate(signer.signing_cert.dump())
        key = serialization.load_der_private_key(signer.signing_key.dump(), password=None)
        usage = cert.extensions
    except Exception as exc:
        # A PKCS#12 file can hold just a certificate, or an unsupported key type.
        raise CredentialError("Invalid signing credentials") from exc

    now = datetime.now(timezone.utc)
    if not cert.not_valid_before_utc <= now <= cert.not_valid_after_utc:
        raise CredentialError("Certificate outside validity period")
    if not (
        isinstance(key, rsa.RSAPrivateKey) and key.key_size >= 2048
        or isinstance(key, ec.EllipticCurvePrivateKey) and key.key_size >= 256
    ):
        raise CredentialError("Unsupported signing key")
    if key.public_key() != cert.public_key():
        raise CredentialError("Certificate and signing key differ")

    for extension in usage:
        value = extension.value
        if isinstance(value, x509.KeyUsage) and not (value.digital_signature or value.content_commitment):
            raise CredentialError("Certificate cannot sign documents")
        if isinstance(value, x509.ExtendedKeyUsage) and not any(
            oid in value for oid in (
                x509.ObjectIdentifier("1.3.6.1.5.5.7.3.36"),  # id-kp-documentSigning
                x509.ExtendedKeyUsageOID.ANY_EXTENDED_KEY_USAGE,
            )
        ):
            raise CredentialError("Extended key usage does not permit document signing")
    return signer


def _top_level_names(root) -> set:
    """Return the field names that a new top-level field could collide with."""
    if "/AcroForm" not in root:
        return set()
    form = root["/AcroForm"]
    if not isinstance(form, generic.DictionaryObject) or "/Fields" not in form:
        raise FormError("Invalid form")
    names, seen = set(), set()
    pending = [form["/Fields"]]
    while pending:
        entries = pending.pop()
        if not isinstance(entries, generic.ArrayObject):
            raise FormError("Invalid field list")
        # Iterating yields raw references, so each object is visited only once.
        for entry in entries:
            if isinstance(entry, generic.IndirectObject):
                key = (entry.idnum, entry.generation)
                if key in seen:
                    raise FormError("Repeated field")
                seen.add(key)
            field = entry.get_object()
            if not isinstance(field, generic.DictionaryObject):
                raise FormError("Invalid field")
            name = field["/T"] if "/T" in field else ""
            if name:
                # Its children are called "name.child", so they cannot collide.
                names.add(name)
            elif "/Kids" in field:
                # An empty name adds no prefix: the children act as top-level fields.
                pending.append(field["/Kids"])
    return names


def sign(data: bytes, p12: bytes, password: bytes) -> bytes:
    """Sign with the supplied local identity. The recipient verifies trust."""
    signer = _load_signer(p12, password)
    writer = IncrementalPdfFileWriter(BytesIO(data), strict=True)
    # A document can already hold a field with this name, such as an empty visible box. Leave it alone.
    used = _top_level_names(writer.root)
    name = "BloodyPDFSignature"
    while name in used:
        name += "_"
    signature = signers.PdfSignatureMetadata(
        field_name=name,
        md_algorithm="sha256",
        subfilter=fields.SigSeedSubFilter.PADES,
    )
    output = BytesIO()
    signers.sign_pdf(writer, signature, signer=signer, output=output)
    return output.getvalue()
