from adaptive import Allocator, STAGES

def probed():
    a=Allocator()
    for mode,gain in zip(STAGES,[10,3,1]):
        assert a.choose(60)==(mode,'probe')
        a.observe(mode,gain,1)
    return a

if __name__=='__main__':
    a=probed()
    assert a.choose(20)==('beam','rate')
    assert a.choose(.5)[0]!='beam'
    a.observe('beam',0,1)
    assert a.choose(20)[0]!='beam'
    a=probed()
    choices=[]
    for turn in range(50):
        m,reason=a.choose(100)
        choices.append(m)
        a.observe(m,100 if m=='beam' else 0,1)
    assert all(set(choices[i:i+6])==set(STAGES) for i in range(45))
    assert Allocator().choose(60)==('beam','probe')
    print('Allocation checks passed')
