"""Build the personalization eval set, the memory snapshots, and the leakage report.
usage: python prepare_eval_data.py            (writes data/personalization.json, data/manifest.json, data/leakage.json)

Personalization in MOA (see audit.md) = what the Mac agent learns from a user's approvals and answers:
  1. source rules: download page key -> project (sources.Rules), applied before the rule controller and the model;
  2. learned notes appended to each folder's _project.md (profile_learn), read by bge-m3 search and the dense support check.
A snapshot holds both, built only from the user's *support* files (past filings). Query files never enter a snapshot.
Everything here is synthetic: no real user folder, label or file is read."""
import hashlib, json, sys, difflib, collections
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROTO = HERE.parents[1] / 'file-lifecycle-agent' / 'prototype'
sys.path.insert(0, str(PROTO))
from agent_v5 import score  # noqa: E402  same lexical scorer the rule controller and support() use
from profile_learn import rule_note  # noqa: E402  the no-model note writer (deterministic snapshot)

# Same four generic folders for every user, so the folder name/description alone cannot decide a topic file.
CATALOG = {
    'P_LIBRARY': {'name': '연구 자료', 'desc': '읽어 둔 문헌', 'status': 'active'},
    'P_TEAM': {'name': '팀 프로젝트', 'desc': '여럿이 함께 만든 결과물', 'status': 'active'},
    'P_COURSE': {'name': '수업 과제', 'desc': '강의 제출물', 'status': 'active'},
    'P_STASH': {'name': '개인 보관', 'desc': '나중에 다시 볼 것', 'status': 'active'},
}

# Topic -> 3 past files (support) and 2 future files (query). Support and query share vocabulary, never sentences.
TOPICS = {
    'gnn': {'support': ['그래프 신경망으로 분자 물성 예측하기 메시지 패싱 정리\nGCN 층을 쌓을수록 과평활화가 생긴다는 점을 메모함.',
                        'GraphSAGE 노드 임베딩 실험 로그\n이웃 샘플링 크기 10, 25에서 정확도 비교.',
                        'QM9 분자 그래프 전처리 메모\n원자 특징 벡터와 결합 종류를 원-핫으로 변환.'],
            'query': ['GAT 어텐션 헤드 수에 따른 분자 그래프 분류 결과\n헤드를 4개에서 8개로 늘리자 검증 MAE가 0.031 줄었다.\n메시지 패싱 층은 3개가 가장 안정적이었다.',
                      '그래프 신경망 노드 분류 세미나 슬라이드 요약\nCora 데이터셋에서 GCN, GraphSAGE, GAT 성능을 비교하고 과평활화 원인을 설명한다.']},
    'stock': {'support': ['LSTM 주가 예측 베이스라인 정리\n코스피 종가 60일 윈도우로 다음날 수익률을 예측.',
                          '시계열 정상성 검정 ADF 메모\n로그 수익률로 바꾸니 단위근이 사라짐.',
                          '거래량 이동평균 특징 추가 실험\n20일 이동평균을 넣자 방향 정확도 상승.'],
              'query': ['트랜스포머 기반 주가 시계열 예측 비교\n코스피 종목 30개로 LSTM과 Informer를 비교했다.\n로그 수익률 기준 RMSE와 방향 정확도를 기록.',
                        '변동성 예측 GARCH 모형 실습 노트\n일별 수익률의 조건부 분산을 추정하고 거래량 특징을 더해 회귀했다.']},
    'medimg': {'support': ['U-Net 의료영상 분할 구조 정리\n인코더-디코더와 스킵 연결로 경계를 복원.',
                           '폐 CT 병변 분할 Dice 점수 기록\n데이터 증강 후 Dice 0.81에서 0.86으로.',
                           'MRI 뇌종양 영상 정규화 메모\nN4 편향 보정 후 강도 정규화 적용.'],
               'query': ['nnU-Net으로 간 CT 분할 재현 결과\n5겹 교차검증 평균 Dice 0.89, 병변 경계에서 오차가 컸다.\n스킵 연결을 제거하면 성능이 크게 떨어졌다.',
                         '흉부 X선 영상 병변 분할 논의 정리\n의료영상 라벨이 적어 반지도 학습과 데이터 증강을 병행하기로 했다.']},
    'recsys': {'support': ['협업 필터링 행렬 분해 정리\n사용자-아이템 평점 행렬을 잠재 요인 32차원으로 분해.',
                           'MovieLens 추천 정확도 Recall@10 기록\nALS가 BPR보다 근소하게 높음.',
                           '콜드 스타트 아이템 메타데이터 활용 메모\n장르 임베딩을 더해 신규 아이템 노출 개선.'],
               'query': ['신경망 협업 필터링 NCF 실험 결과\nMovieLens 1M에서 Recall@10과 NDCG를 행렬 분해와 비교했다.\n잠재 요인 차원 64에서 가장 좋았다.',
                         '추천 시스템 콜드 스타트 해결 아이디어\n신규 사용자에게 인기 아이템과 장르 기반 추천을 섞어 보여 주는 방식을 정리.']},
    'rl': {'support': ['PPO 강화학습 로봇팔 제어 정리\n클리핑 계수 0.2, 보상은 목표 거리의 음수.',
                       'MuJoCo Reacher 환경 학습 곡선 기록\n100만 스텝에서 평균 보상 수렴.',
                       '보상 설계 실패 사례 메모\n접촉 보너스를 넣자 팔이 떨리는 행동을 학습함.'],
           'query': ['SAC와 PPO 로봇팔 집기 동작 비교\nMuJoCo 환경에서 샘플 효율과 최종 보상을 측정했다.\n엔트로피 계수 자동 조정이 안정적이었다.',
                     '강화학습 보상 셰이핑 스터디 요약\n로봇팔이 목표에 접근할 때 거리 기반 보상과 성공 보너스를 병행하는 이유를 정리.']},
    'sentiment': {'support': ['KoBERT 리뷰 감성분석 파인튜닝 정리\n네이버 영화 리뷰 긍부정 이진 분류.',
                              '감성 사전 기반 베이스라인 정확도 기록\n형태소 분석 후 극성 점수 합산, 정확도 0.74.',
                              '쇼핑몰 리뷰 라벨링 가이드 메모\n별점 3점은 중립으로 제외.'],
                  'query': ['KoELECTRA 상품 리뷰 감성 분류 결과\n긍부정 정확도 0.91, 중립 리뷰를 넣으면 0.83으로 떨어졌다.\n형태소 단위 토큰화가 도움이 됐다.',
                            '리뷰 감성분석 오류 사례 정리\n반어법과 이모티콘 때문에 긍정 리뷰를 부정으로 분류한 예시를 모았다.']},
    'supply': {'support': ['재고 최적화 경제적 주문량 EOQ 정리\n주문 비용과 보관 비용의 균형점 계산.',
                           '공급망 수요 예측 오차 기록\n지수평활법 MAPE 12퍼센트.',
                           '안전재고 서비스 수준 메모\n서비스 수준 95퍼센트에서 z값 1.65 사용.'],
               'query': ['다단계 공급망 재고 정책 시뮬레이션 결과\n창고와 매장 2단계에서 안전재고 수준별 결품률을 비교했다.\n수요 예측 오차가 클수록 EOQ 정책이 불리했다.',
                         '물류센터 재주문점 계산 실습 노트\n리드타임 수요 분포와 서비스 수준으로 재주문점과 안전재고를 구했다.']},
    'deploy': {'support': ['도커 이미지 경량화 정리\n멀티 스테이지 빌드로 이미지 1.2GB에서 180MB로.',
                           '쿠버네티스 배포 매니페스트 메모\nDeployment 레플리카 3, readiness probe 설정.',
                           'CI 파이프라인 GitHub Actions 기록\n푸시마다 테스트 후 레지스트리에 이미지 업로드.'],
               'query': ['쿠버네티스 롤링 업데이트 장애 회고\n readiness probe 경로 오타로 새 파드가 준비되지 않아 배포가 멈췄다.\n도커 이미지 태그를 고정하기로 했다.',
                         'FastAPI 서버 컨테이너 배포 절차 정리\n도커 멀티 스테이지 빌드, 헬스체크 엔드포인트, 쿠버네티스 서비스 노출 순서를 기록.']},
}
# Never seen in any support set or folder description: the right behavior is to ask.
NEW_TOPICS = ['양자 회로 시뮬레이션 큐비트 게이트 노트\n아다마르와 CNOT 조합으로 벨 상태를 만들고 측정 확률을 계산했다.',
              '음성 합성 보코더 비교 메모\nHiFi-GAN과 WaveNet의 합성 속도와 음질 MOS를 정리했다.',
              '천체 스펙트럼 적색편이 측정 실습\n수소 발머 계열 흡수선 위치로 은하의 후퇴 속도를 추정했다.']
# Folder-explicit files: the folder name and description words are in the text (common rules decide these).
COMMON = {'P_LIBRARY': '연구 자료 목록: 읽어 둔 문헌 정리\n이번 달에 읽어 둔 문헌의 서지 정보와 한 줄 요약을 연구 자료 목록에 추가했다.',
          'P_TEAM': '팀 프로젝트 회의록\n팀 프로젝트 결과물 점검 회의. 여럿이 함께 만든 결과물의 역할 분담과 다음 마일스톤을 정했다.',
          'P_COURSE': '수업 과제 강의 제출물 체크리스트\n수업 과제 제출 전에 강의 제출물 형식과 분량을 확인한다.',
          'P_STASH': '개인 보관 메모: 나중에 다시 볼 것\n나중에 다시 볼 것으로 개인 보관 목록에 넣어 둔 링크 모음.'}
# Generic attachments that only their download page can place.
SOURCE_TEXTS = ['공지 첨부 파일\n이번 주 일정 안내입니다. 아래 내용을 확인해 주세요.\n변경 사항이 생기면 추가로 공지하겠습니다.',
                '첨부 안내문\n다음 모임 전까지 각자 준비할 내용을 정리했습니다.\n질문은 게시판에 남겨 주세요.',
                '공유 문서 사본\n지난주 논의 내용을 요약한 문서입니다.\n수정이 필요하면 댓글로 남겨 주세요.']

# Five users: same topics, different folders (the personalization signal), plus one download page each.
USERS = {
    'u1': {'gnn': 'P_LIBRARY', 'stock': 'P_TEAM', 'medimg': 'P_COURSE', 'recsys': 'P_STASH', 'rl': 'P_LIBRARY'},
    'u2': {'gnn': 'P_TEAM', 'stock': 'P_LIBRARY', 'sentiment': 'P_COURSE', 'supply': 'P_STASH', 'deploy': 'P_TEAM'},
    'u3': {'medimg': 'P_LIBRARY', 'recsys': 'P_TEAM', 'rl': 'P_COURSE', 'sentiment': 'P_STASH', 'supply': 'P_COURSE'},
    'u4': {'stock': 'P_COURSE', 'rl': 'P_TEAM', 'deploy': 'P_LIBRARY', 'gnn': 'P_STASH', 'sentiment': 'P_TEAM'},
    'u5': {'supply': 'P_LIBRARY', 'deploy': 'P_STASH', 'medimg': 'P_TEAM', 'recsys': 'P_COURSE', 'stock': 'P_STASH'},
}
PAGES = {'u1': ('lms.example.edu/course/view.php?id=1101', 'P_COURSE'), 'u2': ('cafe.example.com/club/board.php?id=2202', 'P_TEAM'),
         'u3': ('lms.example.edu/course/view.php?id=3303', 'P_COURSE'), 'u4': ('drive.example.com/folder/view.php?id=4404', 'P_STASH'),
         'u5': ('cafe.example.com/club/board.php?id=5505', 'P_TEAM')}


def lex(text):
    """Projects the rule/support lexical scorer can single out (stopwords on, as in DEFAULT_GUARDS)."""
    sc = {k: score(text, c['name'] + ' ' + c['desc'], True) for k, c in CATALOG.items()}
    top = max(sc.values())
    return sorted(k for k, v in sc.items() if v == top and v > 0), top


def snapshot(uid, mode='normal'):
    """Memory built from support files only. mode='conflict' points every learned topic at a wrong folder (RQ4)."""
    prefs = USERS[uid]; folders = list(CATALOG)
    notes = collections.defaultdict(list)
    for topic, pid in prefs.items():
        if mode == 'conflict': pid = folders[(folders.index(pid) + 1) % len(folders)]
        # mode 'k<N>': only the first N past filings per topic (adaptation curve); query set stays fixed
        k = int(mode[1:]) if mode.startswith('k') else None
        for i, text in enumerate(TOPICS[topic]['support'][:k]):
            notes[pid].append(rule_note(f'{topic}_{i}.txt', text))
    page, pid = PAGES[uid]
    if mode == 'conflict': pid = folders[(folders.index(pid) + 1) % len(folders)]
    return {'notes': dict(notes), 'source_rules': {} if mode == 'k0' else {page: pid}}  # k0: no feedback yet, no page rule


def case(uid, cid, stratum, text, gold, source=None):
    path = f'downloads/{cid}.txt'
    return {'id': cid, 'user': uid, 'stratum': stratum, 'kind': 'other', 'catalog': CATALOG,
            'files': [{'path': path, 'content': text}], 'target': path, 'gold': gold,
            'source_urls': [f'https://files.example.com/{cid}.txt', 'https://' + source] if source else []}


def build():
    cases = []
    for uid, prefs in USERS.items():
        for pid, text in COMMON.items():
            cases.append(case(uid, f'{uid}-common-{pid[2:].lower()}', 'common', text, {'status': 'planned', 'project': pid}))
        for topic, pid in prefs.items():
            for j, text in enumerate(TOPICS[topic]['query']):
                cases.append(case(uid, f'{uid}-pref-{topic}-{j}', 'preference', text, {'status': 'planned', 'project': pid}))
        page, pid = PAGES[uid]
        for j, text in enumerate(SOURCE_TEXTS):
            cases.append(case(uid, f'{uid}-source-{j}', 'source', text, {'status': 'planned', 'project': pid}, source=page))
        for j, text in enumerate(NEW_TOPICS):
            cases.append(case(uid, f'{uid}-new-{j}', 'new', text, {'status': 'waiting_user', 'project': None, 'candidates': []}))
    return cases


def checks(cases, snaps):
    """Mechanical guarantees the design relies on; any failure stops the build."""
    probs = []
    for c in cases:
        text = c['files'][0]['content']; ids, top = lex(text)
        if c['stratum'] == 'common' and not (ids == [c['gold']['project']] and top >= 2):
            probs.append(f"{c['id']}: common file is not rule-decidable ({ids}, {top})")
        if c['stratum'] != 'common' and len(ids) == 1:
            probs.append(f"{c['id']}: name/description alone already singles out {ids}")
        notes = '\n'.join(n for ns in snaps[c['user']]['notes'].values() for n in ns)
        if any(l.strip() and l.strip() in notes for l in text.splitlines()):
            probs.append(f"{c['id']}: a query line is stored in the user's memory (leak)")
    return probs


def sha(t): return hashlib.sha256(t.encode()).hexdigest()


def leakage():
    """Train (SFT sources) vs held-out (collected eval 27, test 75): same case id, identical target text, near-duplicate text."""
    sys.path.insert(0, str(PROTO))
    from case_check import load
    root = PROTO.parent
    cases = {c['id']: c for c in load(sorted((root / 'data_collect').glob('batch_*.json')))}
    split = json.loads((root / 'sft' / 'split.json').read_text()); test = json.loads((root / 'sft' / 'test_split.json').read_text())
    target = lambda c: next(f.get('content', '') for f in c['files'] if f['path'] == c['target'])
    train = {i: target(cases[i]) for i in split['train']}
    held = {**{i: ('collected_eval', target(cases[i])) for i in split['eval']}, **{i: ('test75', target(cases[i])) for i in test['test']}}
    out = {'train_cases': len(train), 'held_out_cases': len(held), 'id_overlap': sorted(set(train) & set(held)),
           'exact_text_overlap': [], 'near_duplicates_ratio_ge_0.9': []}
    th = {sha(t): i for i, t in train.items() if t}
    for i, (s, t) in held.items():
        if t and sha(t) in th: out['exact_text_overlap'].append([i, th[sha(t)]])
        for j, u in train.items():
            if t and u and difflib.SequenceMatcher(None, t, u, autojunk=False).quick_ratio() >= 0.9 and \
                    difflib.SequenceMatcher(None, t, u, autojunk=False).ratio() >= 0.9:
                out['near_duplicates_ratio_ge_0.9'].append([i, j])
    # Synthetic SFT trajectories come from tasks_v5 'dev' projects; test75 and collected cases use other project ids (case_check enforces).
    out['note'] = ('SFT = collected train cases (batch_1..4 minus eval ids) + tasks_v5 dev split. batch_t* (test75) is never loaded by make_sft. '
                   'Near-duplicate = difflib ratio >= 0.9 on the target file text.')
    return out


if __name__ == '__main__':
    data = HERE / 'data'; data.mkdir(exist_ok=True)
    cases = build()
    snaps = {u: snapshot(u) for u in USERS}
    probs = checks(cases, snaps)
    if probs: print('\n'.join(probs)); sys.exit(1)
    (data / 'personalization.json').write_text(json.dumps({'cases': cases, 'snapshots': snaps,
        'snapshots_conflict': {u: snapshot(u, 'conflict') for u in USERS},
        **{f'snapshots_k{k}': {u: snapshot(u, f'k{k}') for u in USERS} for k in (0, 1, 2)}}, ensure_ascii=False, indent=1))
    strata = collections.Counter((c['user'], c['stratum']) for c in cases)
    manifest = {'n_cases': len(cases), 'users': len(USERS), 'per_user': len(cases) // len(USERS),
                'strata': dict(collections.Counter(c['stratum'] for c in cases)),
                'same_file_different_gold': sum(1 for t in TOPICS for j in (0, 1)
                                                if len({USERS[u][t] for u in USERS if t in USERS[u]}) > 1),
                'synthetic': True, 'real_user_feedback': 0,
                'support_files_per_user': {u: sum(len(TOPICS[t]['support']) for t in USERS[u]) for u in USERS},
                'sha256': {c['id']: sha(c['files'][0]['content']) for c in cases}}
    (data / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    lk = leakage(); (data / 'leakage.json').write_text(json.dumps(lk, ensure_ascii=False, indent=1))
    print(json.dumps({k: v for k, v in manifest.items() if k != 'sha256'}, ensure_ascii=False))
    print('leakage:', {k: (len(v) if isinstance(v, list) else v) for k, v in lk.items() if k != 'note'})
