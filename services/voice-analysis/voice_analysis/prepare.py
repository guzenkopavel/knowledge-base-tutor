"""Explicit preparation, never invoked on call start."""
import argparse,hashlib,json
from pathlib import Path
from huggingface_hub import snapshot_download
from .aligner import MODEL,REVISION
FILES=['model.bin','config.json','tokenizer.json','vocabulary.txt','README.md']

def main():
    parser=argparse.ArgumentParser(description='Explicitly download the pinned optional playback aligner.')
    parser.add_argument('directory',type=Path);args=parser.parse_args()
    target=args.directory.expanduser().resolve()
    snapshot_download(MODEL,revision=REVISION,local_dir=target,
        allow_patterns=FILES)
    manifest={'model':MODEL,'revision':REVISION,'files':{name:hashlib.sha256((target/name).read_bytes()).hexdigest() for name in FILES}}
    (target/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(manifest))
if __name__=='__main__':main()
