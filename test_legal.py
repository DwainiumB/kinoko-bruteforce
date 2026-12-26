"""No search may race or save an input that no controller can make: hop/drift without accelerate and brake.

    python test_legal.py [FOLDER WITH THE KINOKO SAMPLES]          (about 20 s)"""
from pathlib import Path
from random import Random
import sys
import tempfile

import numpy as np

from cpu_beam import raw_block
from cpu_engine import CpuEngine
import section_search as S
from rkg import IllegalInputs, decode_rkg, decode_rkg_bytes, encode_rkg, illegal_frames, legal, parse_rkg

HOME = Path(__file__).resolve().parent


def bad(raw):
    b = raw[..., 0]
    return int((((b & 8) > 0) & ((b & 3) != 3)).sum())


def main(root):
    # The rule itself, for every mix of buttons.
    raw = np.zeros((16, 4), np.int32)
    raw[:, 0] = np.arange(16)
    legal(raw)
    assert raw[:, 0].tolist() == [0, 1, 2, 3, 4, 5, 6, 7, 0, 1, 2, 11, 4, 5, 6, 15]

    ghost = HOME / 'suite-inputs/ryf-rta-0-58-648.rkg'
    data = ghost.read_bytes()
    course, character, vehicle, frames = decode_rkg(ghost)
    assert not illegal_frames(frames)
    # A saved ghost never has one, even when it is asked to.
    broken = list(frames)
    for i in range(1000, 1040):
        broken[i] = (9 + i % 2, *broken[i][1:])                # drift with only A or only B
    assert len(illegal_frames(broken)) == 40 and illegal_frames(broken)[0] == 1002
    ms = parse_rkg(data)['timeMs']
    assert not illegal_frames(decode_rkg_bytes(encode_rkg(course, character, vehicle, broken, ms))[3])
    # A ghost that already has them is refused with a reason.
    import rkg
    keep, rkg._legal_buttons = rkg._legal_buttons, lambda b: b & 15
    dirty = encode_rkg(course, character, vehicle, broken, ms)
    rkg._legal_buttons = keep
    try:
        decode_rkg_bytes(dirty)
        raise AssertionError('accepted')
    except IllegalInputs as exc:
        assert '40 frames (first on frame 1002)' in str(exc), exc

    # The section search's edits.
    r = Random(4)
    A = 1500
    base = np.array([(b, t, round(x * 7), round(y * 7)) for b, t, x, y in frames[A:A + 200]], np.int32)
    edit = S.Mutator(r, 200, [60, 120], (20, 60), None)
    for _ in range(20000):
        assert not bad(edit(base.copy()))

    # The engine: what is raced is the legal version, and equals racing that version.
    block = raw_block(frames)[None, :1100].repeat(2, 0)
    block[0, 1000:1040, 0] = [9 + i % 2 for i in range(40)]
    block[1] = legal(block[0].copy())
    with CpuEngine(course, character, vehicle, workers=2, frames_cap=4400, jobs_cap=8) as eng:
        eng.inputs[:2200] = block.reshape(-1, 4)
        jobs = eng.jobs(2)
        jobs['parent'] = jobs['dest'] = -1
        jobs['frames'] = 1100
        jobs['in_ofs'] = jobs['row_ofs'] = [0, 1100]
        eng.run(2)
        assert not bad(eng.inputs[:2200]) and np.array_equal(eng.rows[:1100], eng.rows[1100:2200])

    # Every whole-race method for a few seconds, and an ending: count what reaches the workers, and read what is saved.
    import json
    import optimizer
    raced = [0, 0]
    real = CpuEngine.run

    def spy(self, n, *args, **kw):
        used = self._jobs[:n]
        end = int((used['in_ofs'] + used['frames']).max()) if n else 0
        raced[0] += bad(self.inputs[:end])                     # what the methods asked for
        real(self, n, *args, **kw)
        raced[1] += bad(self.inputs[:end])                     # what was raced
    CpuEngine.run = spy
    saved = 0
    with tempfile.TemporaryDirectory() as folder:
        for mode in ('beam', 'refine', 'recovery', 'rolling', 'adaptive'):
            out = Path(folder) / mode
            sys.argv = ['optimizer.py', str(ghost), '--mode', 'adaptive' if mode == 'adaptive' else mode, '--out', str(out), '--workers', '6',
                        *(['--seconds', '5'] if mode == 'adaptive' else ['--effort', 'quick'] if mode == 'beam' else ['--samples', '12', '--passes', '1',
                          '--limit', '4', '--last', '400', '--wide'])]
            before = raced.copy()
            optimizer.run(optimizer.options())
            print(mode, 'illegal inputs asked for:', raced[0] - before[0], 'raced:', raced[1] - before[1], flush=True)
        wgm = next((root / 'samples/tracks/warios-gold-mine/ghosts').rglob('*104.983s_057f981.rkg'))
        assert S.main([str(wgm), '--last', '400', '--pop', '512', '--islands', '4', '--minutes', '.15', '--out', str(Path(folder) / 'ending')]) == 0
        for f in Path(folder).rglob('*.rkg'):
            decode_rkg(f)                                      # raises if one has them
            saved += 1
    CpuEngine.run = real
    assert not raced[1] and saved > 6
    print('PASSED', saved, 'saved ghosts read')


if __name__ == '__main__':
    main(Path(sys.argv[1] if len(sys.argv) > 1 else 'D:/Kinoko'))
