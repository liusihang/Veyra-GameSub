"""Fetch exact Veyra 2.2.2 donors and the shared, version-pinned RIFE assets."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
import zipfile

WORK = Path('C:/streaming')
RELEASES = [
    ('protocolbuffers/protobuf', 'v33.4', 'protoc-33.4-win64.zip',
     '0b31be019b9fe45a388e93bf1f16d70afdf9ce5caf958ea47892fbc868b5a1b3'),
    ('Likely7/Veyra-NRVideo', 'v2.2.2', 'Veyra-2.2.2-AMD-win64-portable.zip',
     '782f71034a224b9b43ef9941cf0dd4455231c5feb5477a7d6d8a7c76dfcdfddd'),
    ('liusihang/Veyra-RadioSub', 'v2.2.3-RadioSub', 'Veyra-2.2.3-RadioSub-NVIDIA-Windows-x64.zip',
     '9207c75f4c900eabcebb08176627654c67d64d1838cbda7e9c0b33bd6fd74a8f'),
    ('Likely7/Veyra-NRVideo', 'v2.2.2-sources', 'FFmpeg-9.0.2-Veyra-patched-source.zip',
     'e5d28cdf201a287964e146cf68a36ce1576ba3fa68bfd506ee633fa00305c268'),
    ('Likely7/Veyra-NRVideo', 'v2.2.2-sources', 'Veyra-2.2.1-remoteplay-dovi-source.zip',
     'badadf44952d13b316a03d7ca20e2a8d200a4449346bf06b0e11802a48ca80d4'),
    ('Likely7/Veyra-NRVideo', 'v2.2.2-sources', 'Veyra-2.2.2-rdna3-network-source.zip',
     '20a21b3eacba798bb60a057f78238ab20ef4f14c229507dda9436d5dce80815a'),
]


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    releases = list(RELEASES)
    if os.environ.get('GPU_PACKAGE') == 'NVIDIA':
        releases[1] = (
            'Likely7/Veyra-NRVideo', 'v2.2.2', 'Veyra-2.2.2-NVIDIA-win64-portable.zip',
            'f0cc58393401c72718a12c830f6dd60d1d924b937b0463eee1b2a9da3819c037')
        if os.environ.get('NATIVE_RUN'):
            releases = releases[1:3]
            # Carry the notices of the exact libraries linked in that native
            # build; no AMD executable, model or GPU runtime is reused here.
            releases.append((
                'liusihang/Veyra-RadioSub', 'v2.2.2-RadioSub.3',
                'Veyra-2.2.2-RadioSub.3-AMD-Windows-x64.zip',
                '56a9f535725b2886f21cceb9ff3d254f9b069527a97cbab0f483cd5731af7c5e'))
    for repo, tag, name, expected in releases:
        print('Download verified donor:', name, flush=True)
        subprocess.run(['gh', 'release', 'download', tag, '-R', repo, '-p', name, '-D', str(WORK)],
                       check=True, timeout=600)
        assert sha(WORK / name) == expected, name
    if '--no-sdk' in sys.argv:
        return
    with zipfile.ZipFile(WORK / 'protoc-33.4-win64.zip') as z:
        z.extractall(WORK / 'protoc')
    for key, package, version, expected in [
        ('ort', 'microsoft.ml.onnxruntime.directml', '1.24.4',
         '57e9f11b73437bef7a309496135d4c1f96b1a8e9ddba60013fa27bfc1d788681'),
        ('dml', 'microsoft.ai.directml', '1.15.4',
         '4e7cb7ddce8cf837a7a75dc029209b520ca0101470fcdf275c1f49736a3615b9'),
    ]:
        path = WORK / (key + '.nupkg')
        urllib.request.urlretrieve(f'https://api.nuget.org/v3-flatcontainer/{package}/{version}/{package}.{version}.nupkg', path)
        assert sha(path) == expected, path
        with zipfile.ZipFile(path) as z:
            for member in z.namelist():
                if (key == 'ort' and member.startswith('build/native/include/')) or (key == 'dml' and member.startswith('include/')):
                    z.extract(member, WORK / 'ort-sdk' / key)


if __name__ == '__main__':
    main()
