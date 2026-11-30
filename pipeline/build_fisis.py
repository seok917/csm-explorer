"""
FISIS 원자료(raw/fisis_stats.csv) → 회사·기간별 지표(data/fisis_metrics.csv)
- kics      : 지급여력비율(경과조치 적용 후, %)   kics_pre: 경과조치 적용 전
- p13, p25  : 13·25회차 계약유지율(%)
- prot_init : 개인 보장성 초회보험료(억 원, 그해 1월부터 누적)
- prot_share: 개인 초회보험료 중 보장성 비중
- multiple  : 신계약 CSM 배수 = 신계약 CSM(변동표) ÷ 보장성 초회보험료
              (월납 보장성 상품의 첫 회 보험료가 대부분이라 '월초보험료 대비 CSM'에 가까움. 저축성 신계약 CSM도 분자에 섞이는 근사치)
기간: 12월 → 'YYYY', 6월 → 'YYYY 상반기' (변동표 기간과 같게)
"""
import os
import pandas as pd

import sys
sys.path.insert(0, os.path.dirname(__file__))
import seg
B = seg.BASE
D = os.path.join(B, 'data')


def period(bm):
    bm = str(bm)
    return bm[:4] if bm.endswith('12') else (bm[:4] + ' 상반기' if bm.endswith('06') else None)


# 손익·자본 통계표(업권별 번호만 다르고 계정 코드는 같음): 손익발생원천별 실적 · 재무상태표(부채·자본) · 책임준비금
FIN_LISTS = {'life': dict(pl='SH155', bs='SH151', rsv='SH156'), 'nonlife': dict(pl='SI151', bs='SI147', rsv='SI152')}
FIN_COLS = ['ins_pl', 'inv_pl', 'op_pl', 'net', 'equity', 'roe', 'csm_eq', 'rel_ins']


def fin_metrics(f, mv):
    """손익·자본 지표 (회사·기간별, 억 원·비율). 금감원 FISIS 별도 기준, 손익은 그해 1월부터의 누계(반기 값은 반기 누계)
    - ins_pl 보험손익 · inv_pl 투자손익 · op_pl 영업이익(= 보험손익 + 투자손익, R9가 확인) · net 당기순이익 · equity 자본총계
    - roe     : 당기순이익 ÷ 평균 자기자본((전년 말 + 당해 말) ÷ 2). 연간만 — 전년 말 자본이 통계에 없는 첫해(2023)와 반기는 비움
    - csm_eq  : 기말 CSM(변동표) ÷ 자본총계 — 아직 이익으로 인식하지 않은 CSM이 자본의 몇 배인지
    - rel_ins : CSM 상각(변동표) ÷ 보험손익 — 보험손익이 100억 원 이하면 비율이 흔들려 비움
    통계표가 아직 수집되지 않은 업권·회사는 값이 비어 있을 뿐 오류가 나지 않음(생보는 SH155·SH151 수집 뒤부터)"""
    L = FIN_LISTS[seg.SEG]

    def pick(ln, cd):
        g = f[(f.list_no == ln) & (f.account_cd == cd)]
        g = g[~g['column'].astype(str).str.contains('구성비|당분기')]      # 금액 열만(재무상태표의 구성비 열 제외)
        return g.groupby(['co', 'year']).v.first() / 1e8
    out = pd.DataFrame({'ins_pl': pick(L['pl'], 'A'), 'inv_pl': pick(L['pl'], 'B'), 'op_pl': pick(L['pl'], 'C'),
                        'net': pick(L['pl'], 'G'), 'equity': pick(L['bs'], 'F')})
    if out.empty:                                                        # 통계표가 아직 없음 → 빈 열만(뒤 단계는 그대로 작동)
        return pd.DataFrame(columns=FIN_COLS, index=pd.MultiIndex.from_arrays([[], []], names=['company', 'year']), dtype=float)
    out.index = out.index.set_names(['company', 'year'])
    prev = out.equity.copy()                                             # 전년 말 자본: 연간 기간 YYYY → YYYY−1
    prev.index = pd.MultiIndex.from_tuples([(c, str(int(y) + 1) if len(y) == 4 else None) for c, y in prev.index], names=['company', 'year'])
    avg = (out.equity + prev[prev.index.get_level_values('year').notna()].reindex(out.index)) / 2
    out['roe'] = (out.net / avg).where(avg > 0)
    out = out.join(mv[['close', 'release']], how='left')
    out['csm_eq'] = (out.close / out.equity).where(out.equity > 0)
    out['rel_ins'] = (-out.release / out.ins_pl).where(out.ins_pl > 100)
    return out[FIN_COLS]


def main_nonlife(f):
    """손보 지표(억 원·%·배). 금액은 그해 1월부터의 누계(반기 값은 반기 누계)
    - kics·kics_pre·p13·p25: 생보와 같은 뜻
    - csm_liab   : 부채인 보험계약의 CSM(SI152) — 표 선택 기준(화면 CSM은 공시 주석의 순액)
    - prem_long·prem_auto·prem_gen: 보유보험료(SI138) 장기·자동차·일반 → long_share 장기 비중
    - gmm_ratio  : 장기(일반모형·변동수수료) 보험서비스비용 ÷ 보험수익 (SI150) — 높을수록 보험수익(CSM 상각·예상보험금 등) 중 실제 비용이 큼
    - paa_ratio  : 보험료배분접근법(자동차·일반 등 단기) 보험서비스비용 ÷ 보험수익 — 손해율+사업비율에 가까운 '단기 합산비율'(재보험 전)
    - init_m     : 초회보험료 중 월납(SI028) — 장기보험 신계약 규모(월납 첫 회 보험료의 그해 누계)
    - multiple   : 신계약 CSM ÷ 월납 초회보험료"""
    pick = lambda ln, cd, col=None: (f[(f.list_no == ln) & (f.account_cd == cd) & ((f.column == col) if col else True)]
                                     .groupby(['co', 'year']).v.first())
    out = pd.DataFrame({
        'kics': pick('SI021', 'D'), 'kics_pre': pick('SI021', 'A'),
        'p13': pick('SI025', 'A'), 'p25': pick('SI025', 'B'),
        'csm_liab': pick('SI152', 'A113') / 1e8,
        'prem_long': pick('SI138', 'A') / 1e8, 'prem_auto': pick('SI138', 'B') / 1e8, 'prem_gen': pick('SI138', 'C') / 1e8,
        'gmm_rev': pick('SI150', 'A11', '누계') / 1e8, 'gmm_cost': pick('SI150', 'A21', '누계') / 1e8,
        'paa_rev': pick('SI150', 'A12', '누계') / 1e8, 'paa_cost': pick('SI150', 'A22', '누계') / 1e8,
        'init_m': pick('SI028', 'A3') / 1e8,
    })
    out.index = out.index.set_names(['company', 'year'])
    out['kics'] = out.kics.where(out.kics > 0, out.kics_pre)
    for k in ('p13', 'p25'):                                           # 유지율 0 = 해당 계약 없음(디지털 손보 등)
        out[k] = out[k].where(out[k] > 0)
    tot = out[['prem_long', 'prem_auto', 'prem_gen']].sum(axis=1)
    out['long_share'] = (out.prem_long / tot).where(tot > 0)
    out['gmm_ratio'] = (out.gmm_cost / out.gmm_rev).where(out.gmm_rev > 100)        # 보험수익이 100억 이하면 비율이 흔들려 제외
    out['paa_ratio'] = (out.paa_cost / out.paa_rev).where(out.paa_rev > 100)
    mv = pd.read_csv(os.path.join(D, 'movement.csv'), dtype={'year': str}).set_index(['company', 'year'])
    out = out.join(mv.new.rename('new_csm'), how='left')
    out['multiple'] = (out.new_csm / out.init_m).where(out.init_m >= 30)
    out = out.join(fin_metrics(f, mv), how='left')                     # 손익·자본 지표(보험손익·당기순이익·ROE 등)
    out = out.reset_index().drop(columns=['new_csm'])
    out.round(4).to_csv(os.path.join(D, 'fisis_metrics.csv'), index=False, encoding='utf-8-sig')
    print(f"FISIS 손보 지표 {len(out)}행 · 회사 {out.company.nunique()}곳")
    return out


def main():
    src = os.path.join(B, 'raw', 'fisis_stats.csv')
    if not os.path.exists(src):
        print('FISIS 원자료 없음 — 건너뜀'); return None
    f = pd.read_csv(src, dtype=str)
    f['v'] = pd.to_numeric(f.value, errors='coerce')
    f['year'] = f.base_month.map(period)
    f = f.dropna(subset=['year'])
    if seg.SEG == 'nonlife':
        return main_nonlife(f)
    pick = lambda ln, cd, col=None: (f[(f.list_no == ln) & (f.account_cd == cd) & ((f.column == col) if col else True)]
                                     .set_index(['co', 'year']).v)
    out = pd.DataFrame({
        'kics': pick('SH021', 'D'), 'kics_pre': pick('SH021', 'A'),
        'p13': pick('SH025', 'A'), 'p25': pick('SH025', 'B'),
        'prot_init': pick('SH166', 'A11', '초회') / 1e8, 'ind_init': pick('SH166', 'A1', '초회') / 1e8,
    })
    out.index = out.index.set_names(['company', 'year'])
    out['kics'] = out.kics.where(out.kics > 0, out.kics_pre)      # 경과조치를 쓰지 않는 회사는 '적용 후' 칸이 0 → 적용 전 값
    out['prot_share'] = out.prot_init / out.ind_init
    mv = pd.read_csv(os.path.join(D, 'movement.csv'), dtype={'year': str}).set_index(['company', 'year'])
    out = out.join(mv.new.rename('new_csm'), how='left')
    out['multiple'] = out.new_csm / out.prot_init
    out.loc[out.prot_init <= 0, 'multiple'] = None
    # 금감원 통계의 CSM 잔액(책임준비금 통계의 보험계약마진, 억 원) — 분석 엑셀에 없는 새 기간의 R2(금감원 잔액 대조)에 씀
    out['csm_fisis'] = (f[(f.list_no == 'SH156') & (f.account_cd == 'A113')].groupby(['co', 'year']).v.first() / 1e8).rename_axis(['company', 'year'])
    out = out.join(fin_metrics(f, mv), how='left')                     # 손익·자본 지표(보험손익·당기순이익·ROE 등)
    out = out.reset_index().drop(columns=['ind_init', 'new_csm'])
    out.round(4).to_csv(os.path.join(D, 'fisis_metrics.csv'), index=False, encoding='utf-8-sig')
    print(f"FISIS 지표 {len(out)}행 · 회사 {out.company.nunique()}곳")
    return out


if __name__ == '__main__':
    o = main()
    if o is not None:
        print(o[o.year == '2025'].round(2).sort_values('multiple', ascending=False).to_string())
        print(o[o.company == ('DB손해보험' if seg.SEG == 'nonlife' else '신한라이프')].round(2).to_string())
