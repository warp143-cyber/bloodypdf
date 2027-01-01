"""Return one completed PDF or an authenticated page count on stdout."""

import argparse
import codecs
import io
import os
import stat
import sys

import pikepdf

MAX_PDF = 256 * 1024 * 1024
MAX_CERT = 16 * 1024 * 1024


class Rejected(Exception):
    def __init__(self, status=3):
        self.status = status


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Rejected(14)


def parse(argv):
    parser = Parser(add_help=False, allow_abbrev=False)
    commands = parser.add_subparsers(dest="operation", required=True)
    for name in ("protect", "open", "clean", "sign"):
        cmd = commands.add_parser(name, add_help=False, allow_abbrev=False)
        cmd.add_argument("source")
        if name != "clean":
            cmd.add_argument("--password-file", required=True)
        if name == "protect":
            cmd.add_argument("--owner-password-file", required=True)
            cmd.add_argument("--allow-print", action="store_true")
            cmd.add_argument("--allow-copy", action="store_true")
            cmd.add_argument("--clean-metadata", action="store_true")
        if name == "open":
            cmd.add_argument("--export", action="store_true")
        if name == "sign":
            cmd.add_argument("--p12", required=True)
    return parser.parse_args(argv)


def read_file(path, limit):
    # Reject devices, directories and links before reading any sensitive material.
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise Rejected()
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise Rejected()
        result = f.read(info.st_size + 1)
        if len(result) != info.st_size:
            raise Rejected()
        return result


def secret(path, *, signing=False):
    try:
        raw = read_file(path, 4096)
        if raw.endswith(b"\n"):
            raw = raw[:-1].removesuffix(b"\r")
        # A hidden byte order mark would become part of the password.
        if not raw or raw.startswith(codecs.BOM_UTF8) or any(c in raw for c in (b"\0", b"\n", b"\r")):
            raise Rejected()
        if not signing and len(raw) > 127:
            raise Rejected()
        return raw.decode("utf-8")
    except (OSError, UnicodeDecodeError, Rejected):
        raise Rejected(17) from None


def encryption(args):
    user = secret(args.password_file)
    owner = secret(args.owner_password_file)
    if user == owner:
        raise Rejected(18)
    permissions = pikepdf.Permissions(
        extract=args.allow_copy, print_lowres=args.allow_print,
        print_highres=args.allow_print, modify_annotation=False,
        modify_assembly=False, modify_form=False, modify_other=False,
    )
    return pikepdf.Encryption(owner=owner, user=user, R=6, aes=True,
                              metadata=True, allow=permissions)


def check_unsigned(pdf):
    # A full rewrite would invalidate signatures, including document timestamps.
    if "/Perms" in pdf.Root:
        raise Rejected(11)
    form = pdf.Root.get("/AcroForm")
    if form is not None and int(form.get("/SigFlags", 0)) & 1:
        raise Rejected(11)
    # Direct field dictionaries do not appear in pdf.objects. Check the field
    # tree as well, without following backlinks from widgets to their parents.
    fields = []
    malformed = False

    def add(children):
        nonlocal malformed
        if isinstance(children, pikepdf.Array):
            fields.extend(children)
        elif children is not None:
            malformed = True

    if form is not None:
        add(form.get("/Fields"))
    seen = set()
    while fields:
        field = fields.pop()
        if not isinstance(field, pikepdf.Dictionary):
            malformed = True
            continue
        if field.is_indirect:
            if field.objgen in seen:
                raise Rejected(16)
            seen.add(field.objgen)
        if field.get("/FT") == "/Sig" and field.get("/V") is not None:
            raise Rejected(11)
        add(field.get("/Kids"))
    for obj in pdf.objects:
        if isinstance(obj, pikepdf.Dictionary) and (
            "/ByteRange" in obj or obj.get("/Type") in ("/Sig", "/DocTimeStamp")
        ):
            raise Rejected(11)
    # Report a signature first. Repairing the form would not lift that refusal.
    if malformed:
        raise Rejected(16)


def clean_metadata(pdf):
    if "/Info" in pdf.trailer:
        del pdf.trailer["/Info"]
    if "/Metadata" in pdf.Root:
        del pdf.Root["/Metadata"]


def transform(args):
    data = read_file(args.source, MAX_PDF)
    opening = args.operation == "open"
    password = secret(args.password_file) if opening else ""
    try:
        pdf = pikepdf.Pdf.open(io.BytesIO(data), password=password, attempt_recovery=False)
    except pikepdf.PasswordError:
        if opening:
            raise
        raise Rejected(20) from None
    with pdf:
        # An empty reader password opens without an error, but the file is still encrypted.
        if pdf.is_encrypted and not opening:
            raise Rejected(20)
        if pdf.is_encrypted != opening or not len(pdf.pages):
            raise Rejected()
        if opening:
            if not args.export:
                return str(len(pdf.pages)).encode("ascii")
            if not pdf.owner_password_matched:
                raise Rejected(12)
        check_unsigned(pdf)
        if args.operation == "sign":
            from .signing import CredentialError, FormError, sign
            try:
                return sign(data, read_file(args.p12, MAX_CERT),
                            secret(args.password_file, signing=True).encode("utf-8"))
            except CredentialError:
                raise Rejected(13) from None
            except FormError:
                raise Rejected(16) from None
        protect = args.operation == "protect"
        if args.operation == "clean" or (protect and args.clean_metadata):
            clean_metadata(pdf)
        out = io.BytesIO()
        pdf.save(out, encryption=encryption(args) if protect else False,
                 preserve_pdfa=False, fix_metadata_version=False)
        return out.getvalue()


def main():
    try:
        result = transform(parse(sys.argv[1:]))
        if not 0 < len(result) <= MAX_PDF:
            return 3
        sys.stdout.buffer.write(result)
        sys.stdout.buffer.flush()
        return 0
    except Rejected as error:
        return error.status
    except pikepdf.PasswordError:
        return 10
    except ImportError:
        return 15
    except KeyboardInterrupt:
        return 130
    except Exception:
        # Exceptions from parsers or providers may include file data.
        return 3


if __name__ == "__main__":
    sys.exit(main())
