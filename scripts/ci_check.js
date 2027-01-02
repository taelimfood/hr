#!/usr/bin/env node
/**
 * 태림인사총무HR · HTML/JS 문법 · 구조 · 보안 자동 검증 CI (v2)
 * - Node.js 20+ 내장 모듈만 사용 (외부 npm 설치 불필요)
 * - 수정사항: JS 인쇄 팝업 템플릿 문자열 안의 <script>...<\/script> 오탐(False Positive) 제거
 *   (실제 HTML 주석·<script>·<style> 블록을 HTML5 토크나이저 기준으로 분리한 뒤 외부 잔여 태그만 검사)
 */

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = process.cwd();
let errors = 0;
let warnings = 0;

function fail(file, msg) {
  errors++;
  console.error(`❌ [FAIL] ${file}: ${msg}`);
}
function warn(file, msg) {
  warnings++;
  console.warn(`⚠️ [WARN] ${file}: ${msg}`);
}
function pass(file, msg) {
  console.log(`✅ [PASS] ${file}: ${msg}`);
}

const SECRET_PATTERNS = [
  { name: 'Supabase Secret Key (sb_secret_)', re: /\bsb_secret_[A-Za-z0-9_-]{12,}/ },
  { name: 'Supabase service_role JWT', re: /"role"\s*:\s*"service_role"/ },
  { name: 'GitHub Personal Access Token', re: /\bgh[ps]_[A-Za-z0-9]{20,}/ },
  { name: 'Private Key Block', re: /-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/ },
];

function checkHtmlFile(relPath) {
  const full = path.join(ROOT, relPath);
  const html = fs.readFileSync(full, 'utf8');

  // 1. Structural tag checks (HTML5-accurate: strip comments, real <script>/<style> bodies first)
  if (!/<!DOCTYPE\s+html>/i.test(html.slice(0, 200))) {
    warn(relPath, '파일 상단에 <!DOCTYPE html> 선언이 없습니다.');
  }
  const stripped = html
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<script\b[^>]*>[\s\S]*?<\/script\s*>/gi, '')
    .replace(/<style\b[^>]*>[\s\S]*?<\/style\s*>/gi, '');

  const strayScriptOpen = stripped.match(/<script\b[^>]*>/gi) || [];
  const strayScriptClose = stripped.match(/<\/script\s*>/gi) || [];
  if (strayScriptOpen.length || strayScriptClose.length) {
    fail(relPath, `닫히지 않거나 잘못된 <script> 태그가 발견되었습니다 (열기 ${strayScriptOpen.length}, 닫기 ${strayScriptClose.length}).`);
  }

  const strayStyleOpen = stripped.match(/<style\b[^>]*>/gi) || [];
  const strayStyleClose = stripped.match(/<\/style\s*>/gi) || [];
  if (strayStyleOpen.length || strayStyleClose.length) {
    fail(relPath, `닫히지 않거나 잘못된 <style> 태그가 발견되었습니다 (열기 ${strayStyleOpen.length}, 닫기 ${strayStyleClose.length}).`);
  }

  if (!/<\/body>/i.test(stripped) || !/<\/html>/i.test(stripped)) {
    fail(relPath, '</body> 또는 </html> 닫는 태그가 누락되었습니다.');
  }

  // 2. Security leak check
  for (const pat of SECRET_PATTERNS) {
    if (pat.re.test(html)) {
      fail(relPath, `보안 위험! 공개 파일에 ${pat.name} 패턴이 감지되었습니다.`);
    }
  }

  // 3. Inline JavaScript syntax check via vm.Script (compile-only, no execution)
  const scriptRe = /<script\b([^>]*)>([\s\S]*?)<\/script\s*>/gi;
  let m;
  let blockIdx = 0;
  let checkedBlocks = 0;
  while ((m = scriptRe.exec(html)) !== null) {
    blockIdx++;
    const attrs = m[1] || '';
    const code = m[2] || '';
    if (/\bsrc\s*=/i.test(attrs) || !code.trim()) continue;
    if (/type\s*=\s*["']application\/(ld\+json|json)["']/i.test(attrs)) continue;
    checkedBlocks++;
    const beforeLines = html.slice(0, m.index).split('\n').length;
    try {
      new vm.Script(code, { filename: `${relPath}#script-${blockIdx}`, lineOffset: beforeLines - 1 });
    } catch (err) {
      fail(relPath, `JS 문법 오류 (script #${blockIdx}, 약 ${beforeLines}행 부근): ${err.message}`);
    }
  }

  pass(relPath, `인라인 스크립트 ${checkedBlocks}개 문법·태그·보안 검증 통과 (${Math.round(html.length / 1024)}KB)`);
}

function checkJsonFile(relPath) {
  const full = path.join(ROOT, relPath);
  try {
    const raw = fs.readFileSync(full, 'utf8');
    JSON.parse(raw);
    for (const pat of SECRET_PATTERNS) {
      if (pat.re.test(raw)) {
        fail(relPath, `보안 위험! JSON 파일에 ${pat.name} 패턴이 감지되었습니다.`);
      }
    }
    pass(relPath, 'JSON 문법·보안 검증 통과');
  } catch (err) {
    fail(relPath, `JSON 파싱 오류: ${err.message}`);
  }
}

console.log('=== 태림인사총무HR CI 자동 검증 시작 (v2) ===');

const entries = fs.readdirSync(ROOT);
const htmlFiles = entries.filter(f => f.toLowerCase().endsWith('.html')).sort();
if (!htmlFiles.length) {
  warn('.', '루트 폴더에 검사할 .html 파일이 없습니다.');
}
for (const f of htmlFiles) {
  checkHtmlFile(f);
}

if (fs.existsSync(path.join(ROOT, 'manifest.json'))) {
  checkJsonFile('manifest.json');
}

const dataDir = path.join(ROOT, 'data');
if (fs.existsSync(dataDir) && fs.statSync(dataDir).isDirectory()) {
  for (const f of fs.readdirSync(dataDir).filter(x => x.endsWith('.json')).sort()) {
    checkJsonFile(path.join('data', f));
  }
}

console.log(`\n=== 검증 결과: 오류 ${errors}건 · 경고 ${warnings}건 ===`);
if (errors > 0) {
  console.error('🚨 오류가 발견되어 배포 검증이 실패했습니다. 위 항목을 수정해 주세요.');
  process.exit(1);
}
console.log('🎉 모든 HTML/JS 문법 및 보안 검증을 통과했습니다!');
