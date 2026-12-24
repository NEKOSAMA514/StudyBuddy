from copy import deepcopy

import pytest

from app.analysis.inline_visuals import checked_visuals
from app.analysis.visual_pass import _checked_candidates, _focused_guidance
from app.analysis.visual_rendering import reader_rendering
from app.analysis.visual_affordance import choose_affordance


ANCHOR = "The measurements occupy different positions around a shared reference."
SOURCES = ["甲像更靠近观察者，并横向伸长。", "乙像在标杆正上方，并竖向伸长。"]


def figure():
    return {"kind":"position", "anchor":ANCHOR, "question":"两者的相对位置如何？",
            "reference":"标杆", "observer":"观察者", "evidence":SOURCES.copy(),
            "items":[{"label":"甲像", "position":"nearer", "shape":"horizontal", "evidence":SOURCES[0]},
                     {"label":"乙像", "position":"above", "shape":"vertical", "evidence":SOURCES[1]}]}


def test_position_displays_only_grounded_directions_and_marks():
    f=figure()
    assert checked_visuals([f],ANCHOR,SOURCES)==[f]
    assert _checked_candidates([f],ANCHOR,SOURCES)==[f]
    assert 'position' in _focused_guidance('position')
    assert reader_rendering(f)['reference']=='标杆'


@pytest.mark.parametrize('mutate', [
    lambda f:f.update(reference='另一标杆'),
    lambda f:f.update(observer='旁人'),
    lambda f:f['items'][0].update(position='farther'),
    lambda f:f['items'][1].update(position='below'),
    lambda f:f['items'][0].update(shape='vertical'),
    lambda f:f['items'][0].update(distance=3),
    lambda f:f['items'][0].update(evidence='甲像更靠近观察者'),
    lambda f:f['items'][0].update(label='虚构物'),
])
def test_rejects_invented_location_shape_or_distance(mutate):
    f=figure()
    mutate(f)
    assert not checked_visuals([f],ANCHOR,SOURCES)


def test_cluster_near_and_away_no_invented_points():
    quotes=['甲组很密集但总体偏离中心。','乙组集中在中心附近。']
    f={**figure(),'reference':'中心','observer':None,'evidence':quotes,
       'items':[{'label':'甲组','position':'away','shape':'cluster','evidence':quotes[0]},
                {'label':'乙组','position':'near','shape':'cluster','evidence':quotes[1]}]}
    accepted=checked_visuals([f],ANCHOR,quotes)
    assert len(accepted)==1 and accepted[0]['items']==f['items']
    wrong=deepcopy(f)
    wrong['items'][0]['position']='near'
    assert not checked_visuals([wrong],ANCHOR,quotes)


def test_reroute_existing_spatial_question_only_not_an_abstract_question():
    md=ANCHOR+'\n\n'+' '.join(SOURCES)
    original={'kind':'interpretation','question':'为何形成不同形状、位置如何？','anchor':ANCHOR}
    chosen=choose_affordance(original,md,{})
    assert chosen['kind']=='position' and chosen['anchor']==original['anchor']
    assert '为何' not in chosen['question'] and '位置' in chosen['question']
    non_spatial={**original,'question':'需要哪些条件？'}
    assert choose_affordance(non_spatial,md,{})==non_spatial
    equally_worded=ANCHOR+'\n\n形状是概念分类；位置是定义。'
    assert choose_affordance(original,equally_worded,{})==original


def test_generation_repairs_unique_literal_reference_without_asserting_alias():
    f=figure()
    f.update(reference='旧概念名',question='两像相对旧概念名的位置？')
    assert not checked_visuals([f],ANCHOR,SOURCES)
    accepted=_checked_candidates([f],ANCHOR,SOURCES)
    assert len(accepted)==1 and accepted[0]['reference']=='标杆'
    assert '旧概念名' not in accepted[0]['question']
    assert accepted[0]['items']==f['items']


def test_generation_never_merges_multiple_directional_reference_names():
    f=figure()
    q='丙像在另一标杆正下方。'
    f['evidence'].append(q)
    f['items'].append({'label':'丙像','position':'below','shape':'unspecified','evidence':q})
    f['reference']='旧概念名'
    assert not _checked_candidates([f],ANCHOR,[*SOURCES,q])


def test_generation_restores_exact_conditional_result_labels_not_paraphrases():
    quotes=['若甲群很密集但整体偏离中心，说明稳定性很好而准确性不一定好；','若乙群集中在中心附近，则准确性高，同时稳定性也高。']
    f={**figure(),'reference':'中心','observer':None,'evidence':quotes,
       'items':[{'label':'偏离：准确不一定','position':'away','shape':'cluster','evidence':quotes[0]},
                {'label':'集中：稳定准确','position':'near','shape':'cluster','evidence':quotes[1]}]}
    assert not checked_visuals([f],ANCHOR,quotes)
    accepted=_checked_candidates([f],ANCHOR,quotes)
    assert [i['label'] for i in accepted[0]['items']]==['稳定性很好而准确性不一定好','准确性高，同时稳定性也高']
    bad=deepcopy(f)
    bad['items'][0]['evidence']='若甲群很密集但整体偏离中心，说明稳定性很好；若另一群，也说明准确性好。'
    bad['evidence']=[bad['items'][0]['evidence'],quotes[1]]
    assert not _checked_candidates([bad],ANCHOR,bad['evidence'])
