#!/usr/bin/env python3
"""Build an isolated static storage Debian package, with exact source receipts."""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile


def source_files(root):
    found = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in (".git", "build", "__pycache__", "evidence", ".ci") for part in relative.parts):
            continue
        if path.is_file():
            if path.is_symlink():
                raise RuntimeError(f"source symlink refused: {relative}")
            if path.name in ("LICENSE", "NOTICE") or path.suffix in (".go", ".mod", ".sum", ".proto", ".sql", ".json", ".md", ".yml", ".py"):
                found[str(relative)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def digest(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


PLACEHOLDER_RE = re.compile(
    r"(?i)(^|[^A-Za-z0-9_])(PENDING|TODO|FIXME)([^A-Za-z0-9_]|$)|MISSING LICENSE|DO NOT PUBLISH|VERIFY BEFORE"
)
LICENSE_FILE_RE = re.compile(r"(?i)^(license|sqlite-license|copying|notice|patents)([._-].*)?$")


def read_regular_text(path, label):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"missing or symlinked {label}: {path}")
    raw = path.read_bytes()
    if not raw:
        raise RuntimeError(f"empty {label}: {path}")
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        raise RuntimeError(f"blank {label}: {path}")
    return text


def validate_notice_text(label, text):
    if "\r" in text:
        raise RuntimeError(f"carriage return found in {label}")
    if PLACEHOLDER_RE.search(text):
        raise RuntimeError(f"forbidden placeholder token found in {label}")


def dep5_body(text):
    lines = text.rstrip("\n").split("\n")
    return "\n".join(" ." if line == "" else " " + line for line in lines)


def normalize_license_key(text):
    return " ".join(text.split())


def detect_go_license_spdx(texts):
    joined = "\n".join(texts)
    if "Apache License" in joined and "Version 2.0" in joined:
        return "Apache-2.0"
    if "Redistribution and use in source and binary forms" in joined:
        if "Neither the name" in joined:
            return "BSD-3-Clause"
        return "BSD-2-Clause"
    if "Permission is hereby granted, free of charge" in joined:
        return "MIT"
    if "The author disclaims copyright to this source code" in joined:
        return "blessing"
    return "Third-Party"


def collect_go_copyright(storage_copy, env):
    lic_text = read_regular_text(storage_copy / "LICENSE", "storage LICENSE")
    notice_text = read_regular_text(storage_copy / "NOTICE", "storage NOTICE")
    validate_notice_text("storage LICENSE", lic_text)
    validate_notice_text("storage NOTICE", notice_text)
    if "SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0" not in lic_text:
        raise RuntimeError("storage LICENSE missing SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0")

    goroot = Path(subprocess.check_output(["go", "env", "GOROOT"], env=env, text=True).strip())
    go_lic = read_regular_text(goroot / "LICENSE", "Go stdlib LICENSE")
    go_patents = goroot / "PATENTS"
    go_texts = [go_lic]
    if go_patents.is_file() and not go_patents.is_symlink():
        go_texts.append(read_regular_text(go_patents, "Go stdlib PATENTS"))

    deps_out = subprocess.check_output(
        [
            "go", "list", "-buildvcs=false", "-mod=readonly", "-deps",
            "-f", "{{if .Module}}{{.Module.Path}}\t{{.Module.Version}}\t{{.Module.Dir}}{{end}}",
            "./cmd/xgc-storage", "./cmd/storage-admin",
        ],
        cwd=storage_copy, env=env, text=True,
    )
    modules = {}
    for line in deps_out.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) != 3:
            raise RuntimeError("missing compiled module identity")
        mod_path, mod_ver, mod_dir = parts
        if mod_path == "github.com/XGroundControl/xgc-storage":
            continue
        if not mod_dir or not Path(mod_dir).is_dir():
            raise RuntimeError(f"missing module dir for compiled Go module {mod_path} {mod_ver}: {mod_dir}")
        modules[(mod_path, mod_ver)] = Path(mod_dir)
    if not modules:
        raise RuntimeError("go list returned zero external modules for xgc-storage binaries")

    apache_canonical_key = None
    apache_canonical_text = None
    for (mod_path, _), mod_dir in sorted(modules.items()):
        for cand in sorted(mod_dir.glob("LICENSE*")):
            if cand.is_file() and not cand.is_symlink():
                t = read_regular_text(cand, f"{mod_path}/{cand.name}")
                if "Apache License" in t and "Version 2.0" in t and "TERMS AND CONDITIONS FOR USE" in t:
                    apache_canonical_key = normalize_license_key(t)
                    apache_canonical_text = t
                    break
        if apache_canonical_text:
            break

    chunks = [
        "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/",
        "Upstream-Name: xgc-storage",
        "Upstream-Contact: XGroundControl Maintainers <apt@xgroundcontrol.com>",
        "Source: https://github.com/XGroundControl/xgc-storage",
        "",
        "Files: *",
        "Copyright: 2026 XGC Team",
        "License: LicenseRef-XGC-NonCommercial-1.0",
        dep5_body(notice_text + "\n\n" + lic_text),
        "",
        "Files: go-stdlib/*",
        "Copyright: 2009 The Go Authors",
        "License: BSD-3-Clause",
        "Comment: Statically linked Go standard library runtime and packages.",
        dep5_body("\n\n".join(go_texts)),
    ]

    used_standalone_apache = False
    for (mod_path, mod_ver), mod_dir in sorted(modules.items()):
        found_files = []
        for f in sorted(mod_dir.rglob("*")):
            rel = f.relative_to(mod_dir)
            if len(rel.parts) > 2:
                continue
            if not f.is_file() or f.is_symlink():
                continue
            if f.name.upper() == "LICENSE-LOGO":
                continue
            if f.suffix.lower() in (".go", ".c", ".h", ".s", ".o"):
                continue
            if LICENSE_FILE_RE.match(f.name):
                found_files.append(f)
        if not found_files:
            raise RuntimeError(f"compiled Go module lacks license/notice files: {mod_path} {mod_ver} ({mod_dir})")

        inline_parts = []
        all_texts = []
        deduped_apache = False
        for f in found_files:
            rel_name = f.relative_to(mod_dir).as_posix()
            t = read_regular_text(f, f"{mod_path}@{mod_ver}:{rel_name}")
            all_texts.append(t)
            if (
                apache_canonical_key
                and re.match(r"(?i)^(license|copying)([._-].*)?$", f.name)
                and normalize_license_key(t) == apache_canonical_key
            ):
                used_standalone_apache = True
                deduped_apache = True
                continue
            inline_parts.append(f"--- {rel_name} ---\n{t.rstrip()}")

        spdx = detect_go_license_spdx(all_texts)
        chunks.append("")
        chunks.append(f"Files: go-module/{mod_path}/*")
        chunks.append(f"Copyright: The {mod_path} contributors and the rights holders in its notices")
        chunks.append(f"Comment: Compiled Go module {mod_path} {mod_ver}")
        chunks.append(f"License: {spdx}")
        if deduped_apache and not inline_parts:
            chunks.append(" Full Apache License 2.0 text appears in the standalone Apache-2.0 stanza below.")
        elif deduped_apache and inline_parts:
            chunks.append(" Full Apache License 2.0 text appears in the standalone Apache-2.0 stanza below.")
            chunks.append(" .")
            chunks.append(dep5_body("\n\n".join(inline_parts)))
        else:
            chunks.append(dep5_body("\n\n".join(inline_parts)))

    if used_standalone_apache and apache_canonical_text:
        chunks.append("")
        chunks.append("License: Apache-2.0")
        chunks.append(dep5_body(apache_canonical_text))

    result = "\n".join(chunks) + "\n"
    if "\r" in result:
        raise RuntimeError("generated copyright contains CR")
    for required in (
        "Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/",
        "SPDX-License-Identifier: LicenseRef-XGC-NonCommercial-1.0",
        "The Go Authors",
        "github.com/XGroundControl/xgc-xrpc/go",
        "modernc.org/sqlite",
        "SQLITE-LICENSE",
        "google.golang.org/grpc",
        "Apache License",
    ):
        if required not in result:
            raise RuntimeError(f"generated xgc-storage copyright missing required text: {required}")
    if PLACEHOLDER_RE.search(result):
        raise RuntimeError("generated xgc-storage copyright contains forbidden placeholder token")
    return result, sorted(f"{m}@{v}" for m, v in modules)


def validate_xrpc(module, sums):
    """The stable Go import must resolve to one immutable public snapshot."""
    origin = "github.com/XGroundControl/xgc-xrpc/go"
    version = module.get("Version", "")
    if (module.get("Path") != origin or "Replace" in module or module.get("Main") or
            not re.fullmatch(r"v0\.0\.0-[0-9]{14}-[0-9a-f]{12}", version)):
        raise ValueError("XRPC requires a direct, immutable public module")
    for key, suffix in (("Sum", ""), ("GoModSum", "/go.mod")):
        checksum = module.get(key, "")
        if (not re.fullmatch(r"h1:[A-Za-z0-9+/]{43}=", checksum) or
                f"{origin} {version}{suffix} {checksum}" not in sums.splitlines()):
            raise ValueError("XRPC source or go.mod is missing a locked checksum")
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="absent output artifact .deb")
    parser.add_argument("--architecture", choices=("amd64", "arm64"), required=True)
    parser.add_argument("--distribution", choices=("focal", "jammy", "noble"), required=True)
    parser.add_argument("--preview", action="store_true", help="allow a dirty source snapshot; never a release build")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    output = args.output.absolute()
    if root == output or root in output.parents:
        parser.error("artifact output must be outside the source tree")
    if output.exists() or output.with_suffix(".build.json").exists():
        parser.error("artifact/receipt output already exists")
    root_before = source_files(root)
    source_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    source_dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True))
    if source_dirty and not args.preview:
        parser.error("release package requires committed source; --preview permits an isolated dirty snapshot")
    sdk_env = dict(os.environ, GOWORK="off")
    module = json.loads(subprocess.check_output(
        ["go", "list", "-mod=readonly", "-m", "-json", "github.com/XGroundControl/xgc-xrpc/go"],
        cwd=root, text=True, env=sdk_env))
    sdk_module = validate_xrpc(module, (root / "go.sum").read_text())
    with tempfile.TemporaryDirectory(prefix=".storage-package-", dir=output.parent) as temporary:
        work = Path(temporary)
        storage_copy = work / "storage"
        for relative in root_before:
            target = storage_copy / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / relative, target)
        if source_files(storage_copy) != root_before or source_files(root) != root_before:
            raise RuntimeError("source changed during snapshot; rerun stable batch")
        package = work / "package"
        binary_dir = package / "usr/bin"
        binary_dir.mkdir(parents=True)
        env = dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH=args.architecture, GOWORK="off")
        for source, name in (("xgc-storage", "xgc-storage"), ("storage-admin", "xgc-storage-admin")):
            subprocess.run(["go", "build", "-mod=readonly", "-trimpath", "-o", str(binary_dir / name), "./cmd/" + source], cwd=storage_copy, env=env, check=True)
        for name in ("contracts", "schemas"):
            shutil.copytree(storage_copy / name, package / "usr/share/xgc-storage" / name)
        paths = [path for path in (storage_copy / ".xgc2/product.yml", storage_copy / ".xgc2/release.yml")
                 if path.is_file()]
        if len(paths) != 1:
            raise ValueError("expected exactly one package descriptor")
        metadata = paths[0].read_text()
        version = re.search(r"^    " + args.distribution + r": (\S+)$", metadata, re.MULTILINE).group(1)
        if args.preview:
            version += "+preview." + digest(root_before)[:12]
        control = package / "DEBIAN"
        control.mkdir()
        (control / "control").write_text(
            f"Package: xgc-storage\nVersion: {version}\nArchitecture: {args.architecture}\n"
            "Maintainer: XGroundControl Maintainers <apt@xgroundcontrol.com>\nDepends: ca-certificates\nSection: utils\nPriority: optional\n"
            "Description: Embeddable SQLite owner with an optional XRPC exposure\n"
        )
        copyright_text, compiled_go_modules = collect_go_copyright(storage_copy, env)
        doc_dir = package / "usr/share/doc/xgc-storage"
        doc_dir.mkdir(parents=True, exist_ok=True)
        copyright_file = doc_dir / "copyright"
        copyright_file.write_text(copyright_text, encoding="utf-8")
        os.chmod(copyright_file, 0o644)
        receipt = {
            "format": "xgc2-storage-build-v1", "version": version,
            "architecture": args.architecture, "distribution": args.distribution,
            "source_sha": source_sha, "source_sha256": digest(root_before),
            "xrpc_import": module["Path"],
            "xrpc_module": {key: sdk_module[key] for key in ("Path", "Version", "Sum", "GoModSum")},
            "source_dirty": source_dirty, "preview": args.preview,
            "go_version": subprocess.check_output(["go", "version"], text=True).strip(),
            "sqlite_module": "modernc.org/sqlite v1.46.2", "sqlite_engine": "3.51.3",
            "compiled_go_modules": compiled_go_modules,
            "binaries": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(binary_dir.iterdir())},
            "storage_source_files": root_before,
        }
        (package / "usr/share/xgc-storage/build.json").write_text(json.dumps(receipt, indent=2) + "\n")
        if source_files(root) != root_before:
            raise RuntimeError("source drift before packaging; rerun stable batch")
        artifact = work / "storage.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", str(package), str(artifact)], check=True)
        receipt["deb_sha256"] = hashlib.sha256(artifact.read_bytes()).hexdigest()
        # Publish exclusively: another build cannot be silently overwritten.
        with output.with_suffix(".build.json").open("x") as receipt_file:
            receipt_file.write(json.dumps(receipt, indent=2) + "\n")
            receipt_file.flush()
            os.fsync(receipt_file.fileno())
        os.link(artifact, output)
        print(json.dumps({"artifact": str(output), "sha256": receipt["deb_sha256"], "source_sha256": receipt["source_sha256"], "xrpc_module": receipt["xrpc_module"]}))


if __name__ == "__main__":
    main()
