#!/usr/bin/env python3
"""Search every layer of a `docker save` tarball for a secret value.

Usage:
    docker save -o leaky.tar secret-leaky
    python3 find_secret_in_layers.py leaky.tar "$(cat secret.txt)"

For every layer it prints the layer blob, the files that were ADDED in it, the
whiteout (.wh.*) markers that hide files, and whether the secret value occurs in the
file contents. It also greps the image config (ENV, history) for the value.
Works with the classic `docker save` layout (manifest.json) and the OCI layout
(index.json) that newer Docker versions write.
"""
import io
import json
import sys
import tarfile


def read(tar, name):
    member = tar.extractfile(name)
    return member.read() if member else b""


def layer_names(tar):
    names = tar.getnames()
    if "manifest.json" in names:
        manifest = json.loads(read(tar, "manifest.json"))[0]
        return manifest["Layers"], manifest["Config"]
    index = json.loads(read(tar, "index.json"))
    digest = index["manifests"][0]["digest"].split(":")[1]
    manifest = json.loads(read(tar, f"blobs/sha256/{digest}"))
    layers = ["blobs/sha256/" + l["digest"].split(":")[1] for l in manifest["layers"]]
    return layers, "blobs/sha256/" + manifest["config"]["digest"].split(":")[1]


def open_layer(raw):
    return tarfile.open(fileobj=io.BytesIO(raw), mode="r:*")


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    path, secret = sys.argv[1], sys.argv[2].strip().encode()
    found_anywhere = False
    with tarfile.open(path) as tar:
        layers, config = layer_names(tar)
        print(f"{len(layers)} layer(s) in {path}\n")
        for i, name in enumerate(layers, 1):
            with open_layer(read(tar, name)) as layer:
                files, whiteouts, hits = [], [], []
                for m in layer.getmembers():
                    base = m.name.rsplit("/", 1)[-1]
                    if base.startswith(".wh."):
                        whiteouts.append(m.name)
                    elif m.isfile():
                        files.append(m.name)
                        data = layer.extractfile(m).read()
                        if secret in data:
                            hits.append(m.name)
            print(f"layer {i}: {name}")
            print(f"   files added      : {len(files)}")
            for w in whiteouts:
                print(f"   whiteout (delete): {w}")
            for h in hits:
                print(f"   *** SECRET FOUND in file: {h}")
                found_anywhere = True
            if not hits:
                print("   secret value     : not present")
        config_blob = read(tar, config)
        in_config = secret in config_blob
        print(f"\nimage config/history contains the secret: {in_config}")
        found_anywhere = found_anywhere or in_config
    print("\nRESULT:", "SECRET LEAKED" if found_anywhere else "secret not found in any layer or in the config")
    sys.exit(1 if found_anywhere else 0)


if __name__ == "__main__":
    main()
