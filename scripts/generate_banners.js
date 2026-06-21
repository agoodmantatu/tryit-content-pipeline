/**
 * TryIT — Zero-Cost Banner Generator
 * =====================================
 * Replaces BannerBear/DynaPictures/Canva Enterprise API entirely.
 *
 * How it works: launches a headless Chrome (free, via Puppeteer),
 * injects text into the HTML template, screenshots it as a PNG,
 * uploads to Supabase Storage (free tier), updates the matching
 * current_affairs_feed or exam_notifications row with the public URL.
 *
 * Cost: $0. Puppeteer's bundled Chromium runs entirely on the GitHub
 * Actions runner — no external rendering service, no per-image fee.
 *
 * Usage:
 *   node generate_banners.js --type current_affairs --limit 10
 *   node generate_banners.js --type exam_notifications --limit 10
 */

const puppeteer = require('puppeteer');
const fs = require('fs');
const path = require('path');

const SUPABASE_URL = process.env.SUPABASE_URL;
const SUPABASE_SERVICE_ROLE_KEY = process.env.SUPABASE_SERVICE_ROLE_KEY;

if (!SUPABASE_URL || !SUPABASE_SERVICE_ROLE_KEY) {
  console.error('❌ SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set as env vars.');
  process.exit(1);
}

const CATEGORY_COLORS = {
  national: '#1E3A5F', international: '#7C3AED', sports: '#EA580C',
  awards: '#D97706', appointments: '#059669', schemes: '#0891B2',
  economy: '#DC2626', environment: '#16A34A', science_tech: '#1D4ED8',
  defence: '#92400E', banking_finance: '#0E7490', summit_meeting: '#7C3AED',
};

// Matches TYPE_CONFIG colors already used in src/pages/exam-alerts/ExamAlerts.jsx
// so the banner image and the in-app card always agree visually.
const NOTIFICATION_TYPE_COLORS = {
  new_notification:      '#7C3AED',
  application_open:      '#059669',
  application_closing:   '#DC2626',
  admit_card:            '#D97706',
  exam_date_announced:   '#1D4ED8',
  result_declared:       '#16A34A',
  answer_key_released:   '#0891B2',
  document_verification: '#92400E',
  interview_call:        '#7C3AED',
  final_selection:       '#D97706',
};

const NOTIFICATION_TYPE_LABELS = {
  new_notification:      'New Notification',
  application_open:      'Apply Now',
  application_closing:   'Closing Soon',
  admit_card:            'Admit Card Out',
  exam_date_announced:   'Exam Date',
  result_declared:       'Result Declared',
  answer_key_released:   'Answer Key',
  document_verification: 'Document Verification',
  interview_call:        'Interview Call',
  final_selection:       'Final Selection',
};

function parseArgs() {
  const args = process.argv.slice(2);
  const opts = { type: 'current_affairs', limit: 10 };
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--type') opts.type = args[i + 1];
    if (args[i] === '--limit') opts.limit = parseInt(args[i + 1], 10);
  }
  return opts;
}

async function fetchRowsNeedingBanners(type, limit) {
  const table = type === 'current_affairs' ? 'current_affairs_feed' : 'exam_notifications';
  const idCol = type === 'current_affairs' ? 'ca_id' : 'notification_id';

  const url = `${SUPABASE_URL}/rest/v1/${table}?banner_image_url=is.null&select=*&limit=${limit}&order=created_at.desc`;
  const res = await fetch(url, {
    headers: {
      apikey: SUPABASE_SERVICE_ROLE_KEY,
      Authorization: `Bearer ${SUPABASE_SERVICE_ROLE_KEY}`,
    },
  });
  if (!res.ok) {
    console.error(`❌ Failed to fetch rows: ${res.status} ${await res.text()}`);
    return [];
  }
  return res.json();
}

async function uploadToSupabaseStorage(filename, buffer) {
  const url = `${SUPABASE_URL}/storage/v1/object/content-banners/${filename}`;
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      apikey: SUPABASE_SERVICE_ROLE_KEY,
      Authorization: `Bearer ${SUPABASE_SERVICE_ROLE_KEY}`,
      'Content-Type': 'image/png',
      // FIX: without this header, re-running the generator on a row
      // whose image filename already exists in Storage fails with
      // 409 "Duplicate" — happened on every re-run after a banner
      // reset. x-upsert tells Supabase Storage to overwrite instead
      // of rejecting, which is exactly the behavior we want here.
      'x-upsert': 'true',
    },
    body: buffer,
  });
  if (!res.ok) {
    console.error(`❌ Upload failed for ${filename}: ${res.status} ${await res.text()}`);
    return null;
  }
  return `${SUPABASE_URL}/storage/v1/object/public/content-banners/${filename}`;
}

async function updateRowWithBannerUrl(type, row, bannerUrl) {
  const table = type === 'current_affairs' ? 'current_affairs_feed' : 'exam_notifications';
  const idCol = type === 'current_affairs' ? 'ca_id' : 'notification_id';
  const idVal = type === 'current_affairs' ? row.ca_id : row.notification_id;

  const url = `${SUPABASE_URL}/rest/v1/${table}?${idCol}=eq.${idVal}`;
  const res = await fetch(url, {
    method: 'PATCH',
    headers: {
      apikey: SUPABASE_SERVICE_ROLE_KEY,
      Authorization: `Bearer ${SUPABASE_SERVICE_ROLE_KEY}`,
      'Content-Type': 'application/json',
      Prefer: 'return=minimal',
    },
    body: JSON.stringify({ banner_image_url: bannerUrl }),
  });
  return res.ok;
}

async function renderBanner(page, row, type) {
  let headline, summary, category, color;

  if (type === 'current_affairs') {
    headline = row.headline;
    summary = row.summary;
    category = row.category;
    color = CATEGORY_COLORS[category] || '#1E3A5F';
  } else {
    // FIX: exam alerts previously all used one flat navy color and an
    // almost-empty body (only exam_name_raw, since scraped notifications
    // rarely have a real description). Now: color varies by notification
    // type (matches the in-app ExamAlerts.jsx color scheme exactly), and
    // the body is rebuilt from whatever real fields actually exist —
    // exam name, notification type label, and important date if present
    // — so the card always has real content, never looks empty.
    headline = row.title;
    category = NOTIFICATION_TYPE_LABELS[row.notification_type] || 'Exam Alert';
    color = NOTIFICATION_TYPE_COLORS[row.notification_type] || '#1E3A5F';

    const parts = [];
    if (row.exam_name_raw) parts.push(row.exam_name_raw);
    if (row.description) parts.push(row.description);
    if (row.important_date) {
      const d = new Date(row.important_date);
      if (!isNaN(d)) parts.push(`Important date: ${d.toLocaleDateString('en-IN', { day:'numeric', month:'long', year:'numeric' })}`);
    }
    // FIX: only add a CTA fallback if we genuinely have nothing else —
    // and vary it by notification type so cards don't all read identically
    // even in the worst case where no real description was captured.
    if (parts.length <= 1) {
      const CTA_BY_TYPE = {
        admit_card: 'Download your admit card before the exam date.',
        application_open: 'Applications are open — apply before the deadline.',
        application_closing: 'Last date approaching — apply now.',
        result_declared: 'Check your result on the official portal.',
        exam_date_announced: 'Mark your calendar for this exam.',
        answer_key_released: 'Review the answer key and raise objections if needed.',
        interview_call: 'Check your interview schedule and required documents.',
        new_notification: 'View the full notification for eligibility and dates.',
      };
      parts.push(CTA_BY_TYPE[row.notification_type] || 'Tap to view the full official notification.');
    }
    summary = parts.join(' · ');
  }

  const source = type === 'current_affairs' ? row.source_name : '';

  // Build info-grid chips from rich extracted fields — only shown for
  // exam alerts, only the ones that actually have real data (never
  // shows an empty "null" chip).
  const infoChips = [];
  if (type === 'exam_notifications') {
    if (row.total_posts) infoChips.push({ label: 'Total Posts', value: row.total_posts.toLocaleString('en-IN') });
    if (row.fee_general) infoChips.push({ label: 'Fee (General)', value: `₹${row.fee_general}` });
    if (row.age_min && row.age_max) infoChips.push({ label: 'Age Limit', value: `${row.age_min}–${row.age_max} yrs` });
    if (row.important_dates && row.important_dates.application_end) {
      const d = new Date(row.important_dates.application_end);
      if (!isNaN(d)) infoChips.push({ label: 'Apply By', value: d.toLocaleDateString('en-IN', { day:'numeric', month:'short' }) });
    }
  }

  await page.evaluate((headline, summary, category, source, color, infoChips) => {
    document.getElementById('headlineText').textContent = headline;
    document.getElementById('summaryText').textContent = summary || '';
    document.getElementById('categoryBadge').textContent = category.replace(/_/g, ' ').toUpperCase();
    document.getElementById('sourceText').textContent = source || 'TryIT Educations';
    document.getElementById('dateStamp').textContent = new Date().toLocaleDateString('en-IN', {
      day: 'numeric', month: 'long', year: 'numeric',
    });
    document.body.style.background = `linear-gradient(160deg, ${color}, #0F2140)`;

    const grid = document.getElementById('infoGrid');
    grid.innerHTML = '';
    infoChips.slice(0, 4).forEach(chip => {
      const div = document.createElement('div');
      div.className = 'info-chip';
      div.innerHTML = `<div class="info-chip-label">${chip.label}</div><div class="info-chip-value">${chip.value}</div>`;
      grid.appendChild(div);
    });
  }, headline, summary, category, source, color, infoChips);

  return page.screenshot({ type: 'png' });
}

async function main() {
  const { type, limit } = parseArgs();

  console.log('═'.repeat(60));
  console.log(`  TRYIT BANNER GENERATOR — type=${type}, limit=${limit}`);
  console.log('═'.repeat(60));

  const rows = await fetchRowsNeedingBanners(type, limit);
  console.log(`\n📋 Found ${rows.length} rows needing banner images\n`);

  if (rows.length === 0) {
    console.log('Nothing to do — all caught up.');
    return;
  }

  const templatePath = path.join(__dirname, '..', 'templates', 'banner_template.html');
  const browser = await puppeteer.launch({
    headless: 'new',
    args: ['--no-sandbox', '--disable-setuid-sandbox'], // required on GitHub Actions runners
  });
  const page = await browser.newPage();
  await page.setViewport({ width: 1080, height: 1080 });
  await page.goto(`file://${templatePath}`, { waitUntil: 'networkidle0' });

  let success = 0;
  let failed = 0;

  for (const row of rows) {
    const idVal = type === 'current_affairs' ? row.ca_id : row.notification_id;
    const headline = type === 'current_affairs' ? row.headline : row.title;

    console.log(`🎨 Rendering: ${headline.slice(0, 60)}...`);

    try {
      const screenshot = await renderBanner(page, row, type);
      const filename = `${type}/${idVal}.png`;
      const bannerUrl = await uploadToSupabaseStorage(filename, screenshot);

      if (bannerUrl) {
        const updated = await updateRowWithBannerUrl(type, row, bannerUrl);
        if (updated) {
          console.log(`   ✅ Banner saved: ${bannerUrl}`);
          success++;
        } else {
          console.log(`   ⚠️  Image uploaded but row update failed`);
          failed++;
        }
      } else {
        failed++;
      }
    } catch (err) {
      console.error(`   ❌ Render failed: ${err.message}`);
      failed++;
    }
  }

  await browser.close();

  console.log('\n' + '═'.repeat(60));
  console.log(`  DONE — ${success} banners generated, ${failed} failed`);
  console.log('═'.repeat(60));
}

main().catch((err) => {
  console.error('Fatal error:', err);
  process.exit(1);
});