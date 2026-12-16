"""End-to-end test against the RPMs in a disposable container."""
import base64
import gzip
import hashlib
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE = "http://127.0.0.1:2283"


def request(path, data=None, token=None, content_type="application/json", method=None):
    headers = {}
    if data is not None:
        if isinstance(data, dict):
            data = json.dumps(data).encode()
        headers["Content-Type"] = content_type
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = path if path.startswith("http") else BASE + path
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=30) as r:
        body = r.read()
        return json.loads(body) if "json" in r.headers.get("Content-Type", "") else body


def wait_for(label, callback, seconds=180):
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        try:
            value = callback()
            if value:
                print(f"PASS: {label}", flush=True)
                return value
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last = error
        time.sleep(2)
    raise RuntimeError(f"Timed out waiting for {label}: {last}")


wait_for("server startup and PostgreSQL migrations", lambda: request("/api/server/ping"))
assert b"<html" in request("/").lower()
print("PASS: web UI", flush=True)
manifest = json.loads(Path('/usr/share/immich/www/.csp.json').read_text())
with urllib.request.urlopen(BASE + '/', timeout=30) as response:
    csp = response.headers['Content-Security-Policy']
assert manifest['script-src'] and csp
assert all(value in csp for values in manifest.values() for value in values)
# 3.4.2 also hashes styles from media-player shadow DOM and the PIN input.
empty_style_hash = "'sha256-" + base64.b64encode(hashlib.sha256(b'').digest()).decode() + "'"
assert empty_style_hash in manifest['style-src']
assert any(value != empty_style_hash for value in manifest['style-src'])
print('PASS: web UI inline and component CSP hashes are packaged and served', flush=True)
for port in (8081, 8082):
    metrics = wait_for(f'Prometheus listener on port {port}', lambda: request(f'http://127.0.0.1:{port}/metrics'))
    assert b'# HELP ' in metrics and b'# TYPE ' in metrics
assert request('/api/server/features')['backups'] is False
expected_version = subprocess.check_output(["rpm", "-q", "--qf", "%{VERSION}", "immich"], text=True).split(".")
actual_version = request("/api/server/version")
assert [actual_version[key] for key in ("major", "minor", "patch")] == list(map(int, expected_version))
if os.environ.get("IMMICH_TEST_ML", "1") == "1":
    wait_for("CPU ML service", lambda: request("http://127.0.0.1:3003/ping") == b"pong")
    subprocess.run([
        "runuser", "-u", "immich-ml", "--",
        "/usr/libexec/immich-machine-learning/venv/bin/python", "-c",
        "import os, immich_ml; "
        "assert os.environ.get('ORT_DISABLE_TELEMETRY') == '1'; "
        "import onnx, onnxruntime as ort, numpy as np; "
        "h = onnx.helper; t = onnx.TensorProto.FLOAT; "
        "g = h.make_graph([h.make_node('Add', ['x', 'x'], ['y'])], 'rpm-smoke', "
        "[h.make_tensor_value_info('x', t, [2])], [h.make_tensor_value_info('y', t, [2])]); "
        "m = h.make_model(g, opset_imports=[h.make_opsetid('', 17)], ir_version=9); "
        "s = ort.InferenceSession(m.SerializeToString(), providers=['CPUExecutionProvider']); "
        "assert np.array_equal(s.run(None, {'x': np.array([1, 2], dtype=np.float32)})[0], [2, 4])",
    ], check=True, cwd="/usr/libexec/immich-machine-learning")
    print("PASS: ONNX telemetry disabled by default and CPU inference", flush=True)
wait_for("background workers and core plugin", lambda: "Loaded plugin:" in Path("/tmp/immich-server.log").read_text())

password = str(uuid.uuid4()) + "aA1!"
request("/api/auth/admin-sign-up", {"email": "smoke@example.test", "password": password, "name": "RPM smoke test"})
token = request("/api/auth/login", {"email": "smoke@example.test", "password": password})["accessToken"]
print("PASS: administrator registration and login", flush=True)
# Test photo processing without downloading large external model weights.
# The separate ML checks above exercise its HTTP service and CPU runtime.
config = request("/api/system-config", token=token)
config["machineLearning"]["enabled"] = False
request("/api/system-config", config, token, method="PUT")

subprocess.run(["magick", "-size", "128x128", "xc:red", "/tmp/fixture.jpg"], check=True)
boundary = "rpm-smoke-" + uuid.uuid4().hex
parts = []
for key, value in {"deviceAssetId": "rpm-smoke", "deviceId": "rpm-test", "fileCreatedAt": "2026-11-03T00:00:00Z", "fileModifiedAt": "2026-11-03T00:00:00Z"}.items():
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="assetData"; filename="fixture.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode())
with open("/tmp/fixture.jpg", "rb") as fixture:
    parts.append(fixture.read())
parts.append(f"\r\n--{boundary}--\r\n".encode())
asset = request("/api/assets", b"".join(parts), token, f"multipart/form-data; boundary={boundary}")
asset_id = asset["id"]
print(f"PASS: photo upload ({asset_id})", flush=True)
wait_for("thumbnail generation using Fedora libvips", lambda: request(f"/api/assets/{asset_id}/thumbnail", token=token))
detail = wait_for("ExifTool metadata extraction", lambda: request(f"/api/assets/{asset_id}", token=token).get("exifInfo"))
assert detail["exifImageWidth"] == 128
assert detail["exifImageHeight"] == 128
print("PASS: metadata dimensions", flush=True)

# Exercise 3.4.3's JSON-group filtering with the installed application and
# Fedora ExifTool. A renamed JPEG selects the separate video read-args path,
# matching upstream's regression test without requiring a video encoder.
subprocess.run([
    "runuser", "-u", "immich", "--", "node", "--input-type=module", "-e", r'''
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { copyFile, mkdtemp, rename, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { LoggingRepository } from './dist/repositories/logging.repository.js';
import { MetadataRepository } from './dist/repositories/metadata.repository.js';

const directory = await mkdtemp(join(tmpdir(), 'immich-metadata-smoke-'));
const metadata = new MetadataRepository(LoggingRepository.create());
try {
    for (const filename of ['photo.jpg', 'video.mp4']) {
        const source = join(directory, 'source.jpg');
        const file = join(directory, filename);
        await copyFile('/tmp/fixture.jpg', source);
        await metadata.writeTags(source, { XiaomiSettings: '{"Hdr":"on"}' });
        await rename(source, file);
        const [unfiltered] = JSON.parse(execFileSync('/usr/bin/exiftool', ['-json', file], { encoding: 'utf8' }));
        assert.equal(unfiltered.Hdr, 'on', 'fixture must contain readable embedded JSON');
        const tags = await metadata.readTags(file);
        assert.equal(tags.ImageWidth, 128, 'normal metadata must still be read');
        assert.equal(tags.ImageHeight, 128);
        assert.equal(Object.hasOwn(tags, 'Hdr'), false, 'embedded JSON must be ignored');
    }
} finally {
    await metadata.teardown();
    await rm(directory, { recursive: true, force: true });
}
''',
], check=True, cwd="/usr/libexec/immich/server", timeout=120)
print("PASS: embedded JSON metadata ignored for photo and video paths", flush=True)

# Exercise the shared-link cover query and queue filters fixed in 3.4.1.
shared = request('/api/shared-links', {'type': 'INDIVIDUAL', 'assetIds': [asset_id]}, token=token)
listed = next(link for link in request('/api/shared-links', token=token) if link['id'] == shared['id'])
assert [asset['id'] for asset in listed['assets']] == [asset_id]
public = request('/api/shared-links/me?key=' + shared['key'])
assert public['id'] == shared['id']
assert [asset['id'] for asset in public['assets']] == [asset_id]
assert request(f"/api/assets/{asset_id}/thumbnail?key={shared['key']}")
print('PASS: shared-link cover, public metadata and thumbnail access', flush=True)

for query in ('status=failed', 'status=failed&status=completed', 'status=failed,completed'):
    assert isinstance(request('/api/queues/thumbnailGeneration/jobs?' + query, token=token), list)
try:
    request('/api/queues/thumbnailGeneration/jobs?status=failed,invalid', token=token)
except urllib.error.HTTPError as error:
    assert error.code == 400
else:
    raise AssertionError('Invalid job-status filter was accepted')
print('PASS: single, repeated and comma-separated job-status filters', flush=True)

# The COPR build excludes FUTO Backups but keeps PostgreSQL backup support.
request('/api/jobs', {'name': 'backup-database'}, token=token)
backups = wait_for('database backup job', lambda: request('/api/admin/database-backups', token=token)['backups'])
backup = next(backup for backup in backups if backup['filename'].endswith('.sql.gz'))
dump = gzip.decompress(request('/api/admin/database-backups/' + backup['filename'], token=token))
assert b'PostgreSQL database dump' in dump
print('PASS: database backups remain available without FUTO Backups', flush=True)
