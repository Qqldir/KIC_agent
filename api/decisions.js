// 사람의 결정을 저장한다 — 코멘트 · 검토 완료 (#042).
//
// 왜 서버가 필요한가: 화면의 '저장 / 검토 완료'가 지금까지 **메모리에만** 남아 새로고침하면
// 사라졌다. 이것이 담당자가 실제로 쓸 수 없던 유일한 이유다. 수집·판정은 여전히 등록 IP를
// 가진 기계에서 돈다(법제처는 등록 IP에서만 응답한다) — 서버는 **사람이 결정하는 층만** 맡는다.
//
//   GET  /api/decisions            전부 (최근 것부터 300건)
//   POST /api/decisions            { key, decision, who, note, title }
//
// DB가 없으면 **503 이 아니라 비어 있는 정상 응답**을 돌려준다. 화면이 그걸 보고
// '저장 안 됨(읽기 전용)'으로 표시하고 그대로 돈다 — 설정이 덜 돼도 데모가 죽지 않게.

import { neon } from '@neondatabase/serverless';

const URL_ENV = process.env.DATABASE_URL || process.env.POSTGRES_URL || '';
const sql = URL_ENV ? neon(URL_ENV) : null;

let ready = false;
async function ensure() {
  if (!sql || ready) return;
  await sql`CREATE TABLE IF NOT EXISTS decisions (
    id          BIGSERIAL PRIMARY KEY,
    finding_key TEXT NOT NULL,
    title       TEXT,
    decision    TEXT NOT NULL,
    who         TEXT NOT NULL,
    note        TEXT,
    decided_at  TIMESTAMPTZ NOT NULL DEFAULT now()
  )`;
  await sql`CREATE INDEX IF NOT EXISTS decisions_key ON decisions (finding_key)`;
  ready = true;
}

export default async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store');
  try {
    if (!sql) {
      // DB 미설정 — 화면이 '읽기 전용'으로 돌게 한다
      if (req.method === 'GET') return res.status(200).json({ storage: false, rows: [] });
      return res.status(200).json({ storage: false, saved: false });
    }
    await ensure();

    if (req.method === 'GET') {
      const rows = await sql`SELECT finding_key, title, decision, who, note, decided_at
                             FROM decisions ORDER BY decided_at DESC, id DESC LIMIT 300`;
      // A case can remain active after its last transition drops out of the history page.
      const states = await sql`SELECT DISTINCT ON (finding_key) finding_key, decision
                               FROM decisions WHERE decision <> '저장'
                               ORDER BY finding_key, decided_at DESC, id DESC`;
      return res.status(200).json({ storage: true, rows, states });
    }

    if (req.method === 'POST') {
      const b = typeof req.body === 'string' ? JSON.parse(req.body || '{}') : (req.body || {});
      const key = String(b.key || '').slice(0, 64);
      const decision = String(b.decision || '').slice(0, 32);
      const who = String(b.who || '').slice(0, 64) || '이름 없음';
      if (!key || !['저장', '검토 중', '부서 협의', '검토 완료', '반영 확인', '영향 없음 종결'].includes(decision)) {
        return res.status(400).json({ error: '사건 키와 유효한 처리 단계를 지정하세요' });
      }
      if (String(b.note || '').length > 12000) return res.status(400).json({error:'검토 의견은 12,000자까지 저장 가능합니다.'});
      const [row] = await sql`INSERT INTO decisions (finding_key, title, decision, who, note)
        VALUES (${key}, ${String(b.title || '').slice(0, 300)}, ${decision}, ${who},
                ${String(b.note || '')})
        RETURNING finding_key, title, decision, who, note, decided_at`;
      return res.status(200).json({ storage: true, saved: true, row });
    }

    res.setHeader('Allow', 'GET, POST');
    return res.status(405).json({ error: 'GET 과 POST 만 받습니다' });
  } catch (e) {
    // 저장이 실패해도 화면은 돌아야 한다. 무엇이 실패했는지는 남긴다.
    console.error('decisions:', e);
    return res.status(200).json({ storage: false, error: String(e).slice(0, 200), rows: [] });
  }
}
