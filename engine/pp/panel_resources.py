"""Pinned, offline panel resources copied atomically into persistent user storage."""
import hashlib
import json
from importlib.resources import files
from pathlib import Path
from . import config,data_paths,filelock_util


def manifest():
    return json.loads(files('ppservice').joinpath('data/panel-bundle.json').read_text())


def resource_bytes(name):
    return files('ppservice').joinpath('data/'+manifest()['files'][name]['path']).read_bytes()


def ensure(name):
    info=manifest()['files'][name]
    folder=config.data_dir()/'panel'/info['sha256'][:12]
    destination=folder/Path(info['path']).name
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'prepare.lock').open('a+b') as lock:
        filelock_util.wait_file(lock)
        try:
            if not destination.exists() or hashlib.sha256(destination.read_bytes()).hexdigest()!=info['sha256']:
                raw=resource_bytes(name)
                if hashlib.sha256(raw).hexdigest()!=info['sha256']:
                    raise config.DataMissing('bundled panel integrity check failed')
                data_paths._write(destination,raw)
            sidecar=destination.with_name(destination.name+'.meta.json')
            metadata={k:v for k,v in info.items() if k not in {'path','sha256'}}
            encoded=(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n').encode()
            if not sidecar.exists() or sidecar.read_bytes()!=encoded:
                data_paths._write(sidecar,encoded)
        finally:
            filelock_util.unlock_file(lock)
    return destination
