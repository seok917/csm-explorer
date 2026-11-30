"""
2단계: 자동 검증 엔진 — 규칙 9개(R1~R9, 업권에 자료가 있는 것만)를 회사·연도마다 실행하고 결과를 checks.csv로 저장
상태: 통과 / 주의(사람 확인 필요) / 불일치 / 자료없음
"""
import pandas as pd, numpy as np, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from periods import prev_year_end, sort_labels
import seg
D = seg.DATA
t0 = time.perf_counter()
mv = pd.read_csv(f'{D}/movement.csv', dtype={'year': str})
fz = pd.read_csv(f'{D}/fisis.csv', dtype={'year': str})
lr = pd.read_csv(f'{D}/lossratio.csv')
pc = pd.read_csv(f'{D}/pf_check.csv', dtype={'rep': str})
ns = pd.read_csv(f'{D}/note_signals.csv', dtype={'report': str})
ORDER = sort_labels(mv.year)                      # 기간 목록은 데이터에서 (새 분기 공시가 추가되면 자동 확장)
TOL = lambda x: max(1.0, abs(x) * 0.001)          # 허용오차: 1억 원 또는 0.1% 중 큰 값
out = []
def add(co, y, rule, status, detail): out.append(dict(company=co, year=y, rule=rule, status=status, detail=detail))

# FISIS 지표(build_fisis.py): 손익 통계(R9)와, 생보의 금감원 CSM 잔액(책임준비금 통계 SH156의 보험계약마진 → 분석 엑셀에 없는 새 기간의 R2)
FM = f'{D}/fisis_metrics.csv'
fm = pd.read_csv(FM, dtype={'year': str}) if os.path.exists(FM) else None
API_CSM = ({(r.company, r.year): r.csm_fisis for r in fm.dropna(subset=['csm_fisis']).itertuples()}
           if fm is not None and 'csm_fisis' in fm.columns else {})
# 금감원 통계와 공시 주석의 CSM 범위가 같은 회사인가: 잔액이 있는 지난 기간이 모두 맞았던 회사만(라이나처럼 범위가 다른 회사는 새 기간도 대조하지 않음)
_m = mv.merge(fz, on=['company', 'year']); _m = _m[_m.fisis_close.notna()]
SCOPE_OK = {co: bool(len(g)) and all(abs(a - b) <= TOL(a) for a, b in zip(g.close, g.fisis_close)) for co, g in _m.groupby('company')}

for _, r in mv.iterrows():
    co, y = r.company, r.year
    # R1 항등식: 기초 + 신계약 + 상각 + 이자부리 + 조정 = 기말
    tr = sum(0 if pd.isna(r.get(k, 0)) else r.get(k, 0) for k in ('transfer', 'other'))   # 손보: 계약이전·합병, CSM 열의 손실부담 행(공시 표의 별도 행)
    gap = r.open + r.new + r.release + r.interest + r.adjust + tr - r.close
    if '잔차' in str(r.source):   # 변동 요소 하나를 잔차로 계산한 경우 항등식은 항상 성립 → 검증으로 세지 않음
        add(co, y, 'R1 변동표 항등식', '자료없음', f'변동 요소 일부를 잔차로 산출({r.source.split("·")[-1].strip()}) → 항등식 검증 불가')
    else:
        add(co, y, 'R1 변동표 항등식', '통과' if abs(gap) <= TOL(r.close) else '불일치',
            f'기초+변동−기말 = {gap:,.1f}억')
    # R2 금감원(FISIS) 잔액 대조
    f = fz[(fz.company == co) & (fz.year == y)]
    liab = r.get('close_liab')                                    # 손보: 금감원 통계는 '부채인 보험계약'의 CSM만 → 같은 표의 부채 행과 대조
    has_liab = liab is not None and pd.notna(liab)
    if len(f) and pd.notna(f.fisis_close.iloc[0]) and '순액 범위' in str(r.source):
        t = f.fisis_close.iloc[0]; ex = r.close / t - 1                # 순액만 공시 → 순액 ≥ 부채인 계약 CSM(금감원), +15% 이내로 골랐음
        add(co, y, 'R2 금감원 잔액 대조', '통과' if -0.003 <= ex <= 0.15 else '불일치',
            f'순액만 공시한 표: DART 순액 {r.close:,.0f}억 ≥ FISIS(부채인 계약) {t:,.0f}억, 초과 {ex:+.1%} (자산인 계약의 CSM) — 범위 대조')
    elif len(f) and pd.notna(f.fisis_close.iloc[0]) and (f.fisis_close.iloc[0] != 0 or has_liab):
        v = liab if has_liab else r.close
        d = v - f.fisis_close.iloc[0]
        what = f'DART 부채인 계약 기말 {v:,.0f}억(순액 {r.close:,.0f}억)' if has_liab and abs(liab - r.close) > 0.05 else f'DART 기말 {v:,.0f}억'
        add(co, y, 'R2 금감원 잔액 대조', '통과' if abs(d) <= TOL(v) else '불일치',
            f'{what} vs FISIS {f.fisis_close.iloc[0]:,.0f}억 (차이 {d:,.1f}억)')
    elif len(f) and f.fisis_close.iloc[0] == 0:
        add(co, y, 'R2 금감원 잔액 대조', '자료없음', 'FISIS의 부채인 계약 CSM이 0(장기 계약이 모두 자산 쪽) → 당기·전기 표 연결로 선택, 금감원 대조 불가')
    elif (co, y) in API_CSM and SCOPE_OK.get(co):
        # 표를 고를 때 쓰지 않은 금감원 통계와의 대조 — 새 기간은 기초만 전년 기말에 맞춰 골랐으므로 기말은 독립 검증이 됨
        d = round(r.close - API_CSM[(co, y)], 1) + 0.0
        add(co, y, 'R2 금감원 잔액 대조', '통과' if abs(d) <= TOL(r.close) else '불일치',
            f'DART 기말 {r.close:,.0f}억 vs FISIS {API_CSM[(co, y)]:,.0f}억 (차이 {d:,.1f}억) — 표 선택에 쓰지 않은 금감원 책임준비금 통계와의 독립 대조')
    elif (co, y) in API_CSM:
        add(co, y, 'R2 금감원 잔액 대조', '자료없음', '금감원 통계와 공시 주석의 CSM 집계 범위가 다른 회사(지난 기간 불일치) → 새 기간은 대조하지 않음')
    else:
        add(co, y, 'R2 금감원 잔액 대조', '자료없음', 'FISIS 잔액 미게시 또는 미수집')
    # R3 연속성: 당기 기초 = 전기 기말
    prev = mv[(mv.company == co) & (mv.year == prev_year_end(y))]   # 반기·분기도 기초 = 전년 연말
    if len(prev):
        d = r.open - prev.close.iloc[0]
        add(co, y, 'R3 기초=전기 기말', '통과' if abs(d) <= max(1.0, abs(r.open) * 0.0001) else '불일치',   # 1억 원 또는 0.01% — 0.1%면 큰 회사의 수십억 원 차이(재작성·표 누락)를 놓침
            f'기초 {r.open:,.0f}억 vs 전기 기말 {prev.close.iloc[0]:,.0f}억 (차이 {d:,.1f}억)')
    else:
        add(co, y, 'R3 기초=전기 기말', '자료없음', '전기 자료 없음')

# R4 포트폴리오 합 = 공시 합계 (예상보험금 표)
pc['year'] = pc.rep.str[:4]   # 보고서 연도 기준(당기·전기 표 포함)
for (co, y), g in pc.groupby(['company', 'year']):
    worst = g.loc[g.diff_pct.abs().idxmax()]
    add(co, y, 'R4 포트폴리오 합계 대조', '통과' if abs(worst.diff_pct) <= 0.5 else '불일치',
        f'표 {g.tn.nunique()}개·구간 {len(g)}개 중 최대 차이 {worst.diff_pct:+.2f}% ({worst.bucket})')

# R5 급변 탐지: (a) 1년차 위험보험료 전년 대비 ±50% 이상 (b) 상쇄율이 업계 분포에서 크게 벗어남
t = lr[lr.cat == '합계'].sort_values(['company', 'year'])
t['B1_chg'] = t.groupby('company').B1.pct_change() * 100
for _, r in t.dropna(subset=['B1_chg']).iterrows():
    st = '주의' if abs(r.B1_chg) >= 50 else '통과'
    add(r.company, str(int(r.year)), 'R5 급변 탐지(위험보험료)', st, f'1년차 위험보험료 전년 대비 {r.B1_chg:+.0f}%')
mv['offset'] = (-mv.adjust / mv.new).where(mv.new > 0)        # 신계약이 0인 해(장기보험 판매 전·계약이전)는 상쇄율 없음
for y, g in mv[mv.year.isin([o for o in ORDER if len(o) == 4]) & mv.offset.notna()].groupby('year'):   # 업계 분포는 연간 기간끼리
    gb = g[g.close >= 100]                                          # 분포(중앙값·MAD)는 CSM 100억 원 이상 회사로 — 화면의 업계 중앙값과 같은 기준
    med = gb.offset.median(); mad = (gb.offset - med).abs().median() * 1.4826
    for _, r in g.iterrows():
        z = (r.offset - med) / mad if mad > 0 else 0
        add(r.company, y, 'R5 급변 탐지(상쇄율)', '주의' if abs(z) >= 3 else '통과',
            f'상쇄율 {r.offset:.0%} (업계 중앙값 {med:.0%}, 강건 z {z:+.1f})')

# R6 공시 문구 기반 기준 변경 탐지
for _, r in ns.iterrows():
    add(r.company, r.report[:4], 'R6 기준 변경 문구', '주의', f'[{r.kind}] …{r.text.strip()[:110]}…')

# R7·R8 보험금 예실차비율(공시 주석, extract_claims.py) — 예실차 = 예상손해율 − 실제손해율, 다음 해 보고서의 전기 값과 대조
AE = f'{D}/ae_auto.csv'
if os.path.exists(AE):
    from extract_claims import tol
    for _, r in pd.read_csv(AE, dtype={'year': str, 'report': str}).iterrows():
        co, y = r.company, r.year
        f = lambda e, a, g: f'예상 {e:.2f}% − 실제 {a:.2f}% = {e - a:+.2f}%p'
        if not r.gap_given:
            add(co, y, 'R7 예실차 산식', '자료없음', '예실차 칸이 비어 있어 예상 − 실제로 계산')
        elif not r.ident_ok:
            add(co, y, 'R7 예실차 산식', '불일치', f'{f(r.exp, r.act, r.ae)} vs 공시 예실차 {r.ae:+.2f}%p')
        elif isinstance(r.other_bad, str) and r.other_bad:
            add(co, y, 'R7 예실차 산식', '주의', f'{f(r.exp, r.act, r.ae)} (쓴 표는 맞음) · 같은 값을 적은 다른 표가 다름 — {r.other_bad}')
        else:
            add(co, y, 'R7 예실차 산식', '통과', f'{f(r.exp, r.act, r.ae)}, 공시 {r.ae:+.2f}%p (허용 ±{tol(r.dec):g}%p)')
        if r.scope != '당기':
            add(co, y, 'R8 예실차 재공시 대조', '자료없음', f'{y} 보고서에 표가 없어 {r.report[:4]} 보고서의 전기 값을 사용')
        elif pd.isna(r.re_ae):
            add(co, y, 'R8 예실차 재공시 대조', '자료없음', '다음 해 보고서가 아직 없거나 전기 값을 싣지 않음')
        else:
            t = tol(min(r.dec, r.re_dec))
            ok = abs(r.exp - r.re_exp) <= t and abs(r.act - r.re_act) <= t and abs(r.ae - r.re_ae) <= t
            add(co, y, 'R8 예실차 재공시 대조', '통과' if ok else '주의',
                f'{y} 보고서 {r.exp:g}/{r.act:g}/{r.ae:+g} vs 다음 해 보고서의 전기 {r.re_exp:g}/{r.re_act:g}/{r.re_ae:+g} (예상/실제/예실차, 허용 ±{t:g}%p)')

# R9 손익 항등식(금감원 FISIS 손익 통계): 보험손익 + 투자손익 = 영업이익 — 화면에 쓰는 손익 계정을 맞게 읽었는지 확인(화면 기간만)
if fm is not None and {'ins_pl', 'inv_pl', 'op_pl'} <= set(fm.columns):
    shown = set(zip(mv.company, mv.year))
    for r in fm.dropna(subset=['ins_pl', 'inv_pl', 'op_pl']).itertuples():
        if (r.company, r.year) not in shown:
            continue
        gap = round(r.ins_pl + r.inv_pl - r.op_pl, 1) + 0.0            # + 0.0: '-0.0억'으로 찍히지 않게
        add(r.company, r.year, 'R9 손익 항등식', '통과' if abs(gap) <= max(1.0, abs(r.op_pl) * 0.001) else '불일치',
            f'보험손익 {r.ins_pl:,.0f}억 + 투자손익 {r.inv_pl:,.0f}억 − 영업이익 {r.op_pl:,.0f}억 = {gap:,.1f}억 (금감원 FISIS 손익 통계)')

ck = pd.DataFrame(out)
# 검토 메모(사람이 원문을 확인하고 남긴 판단)를 결합 → 감사 추적
rv = pd.read_csv(f'{D}/review_notes.csv', dtype=str)
ck['decision'] = ''; ck['note'] = ''
for _, n in rv.iterrows():
    m = (ck.rule == n.rule) & ck.status.isin(['불일치', '주의'])
    if n.company != '*': m &= (ck.company == n.company) & (ck.year == n.year)
    ck.loc[m, 'decision'] = n.decision; ck.loc[m, 'note'] = n.note
flag = ck.status.isin(['불일치', '주의'])
print(f'검토 메모: 걸린 항목 {flag.sum()}건 중 {(flag & (ck.decision != "")).sum()}건 기록, 미기록 {(flag & (ck.decision == "")).sum()}건')
ck.to_csv(f'{D}/checks.csv', index=False, encoding='utf-8-sig')
el = time.perf_counter() - t0
print(f'검증 {len(ck)}건 · {ck.company.nunique()}개사 · {el:.2f}초')
print(ck.pivot_table(index='rule', columns='status', values='company', aggfunc='count', fill_value=0).to_string())
print(ck[ck.status.isin(['불일치'])].to_string())
