"""Check that only identical intermediate ghosts share replay work."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from cpu_engine import search_session, replay_cache
from rkg import parse_rkg
import refine

def test_replay_cache():
    source=Path('runs/exact-refine/input.rkg')
    data=source.read_bytes()
    ms=parse_rkg(data)['timeMs']
    with TemporaryDirectory() as tmp, patch.object(refine,'simulate',wraps=refine.simulate) as sim:
        path=Path(tmp)/'copy.rkg'
        path.write_bytes(data)
        with search_session():
            first=refine.verified_input(source,ms)
            original=first[0]
            first.clear()
            first.checkpoints.clear()
            with search_session():
                cached=refine.verified_input(path,ms)
                assert cached[0]==original and cached.checkpoints
                assert not cached.trajectory.flags.writeable and sim.call_count==1
            path.write_bytes(b'bad')
            try: refine.verified_input(path,ms)
            except ValueError: pass
            else: raise AssertionError('changed file was reused')
            path.write_bytes(data)
            try: refine.verified_input(path,ms+1)
            except ValueError: pass
            else: raise AssertionError('different expected finish was reused')
            final=refine.verify(path,ms,cached.exact_ms)
            assert final.checkpoints==cached.checkpoints and sim.call_count==3
        assert replay_cache() is None
        with search_session():
            refine.verified_input(path,ms)
            assert sim.call_count==4
    print('Replay cache isolation, changed bytes, finish validation and fresh final passed')

if __name__=='__main__':
    test_replay_cache()
