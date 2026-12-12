import jsPDF from 'jspdf';
import autoTable from 'jspdf-autotable';
import QRCode from 'qrcode';

// jsPDF's built-in fonts are Latin-1 only; strip characters they cannot render.
const clean = (s) => String(s ?? '').replace(/[—–]/g, '-').replace(/[‘’]/g, "'").replace(/[“”]/g, '"').replace(/[^\x20-\xFF\n]/g, '');

const OPINION_TEXT = {
  Unqualified: (f, s, std) => `We have audited the accompanying dataset "${f}" against the ${std} standard. In our opinion the data presents fairly, in all material respects, with a compliance score of ${s}/100.`,
  Qualified: (f, s, std) => `We have audited the accompanying dataset "${f}" against the ${std} standard. In our opinion, except for the matters described under Key Audit Matters, the data presents fairly (score ${s}/100).`,
  Adverse: (f, s, std) => `We have audited the accompanying dataset "${f}" against the ${std} standard. Because of the significance of the matters described under Key Audit Matters, the data does not present fairly and does not comply with the standard (score ${s}/100).`,
};

export const generatePDF = async (data) => {
  const doc = new jsPDF();
  const W = doc.internal.pageSize.width;
  const H = doc.internal.pageSize.height;
  const M = 14;
  let y = 18;
  const { scores, analysis = {}, provenance = {}, standard, opinion } = data;

  const ensure = (need) => { if (y + need > H - 18) { doc.addPage(); y = 18; } };
  const heading = (t) => { ensure(14); doc.setFont('helvetica', 'bold'); doc.setFontSize(11); doc.setTextColor(20); doc.text(t, M, y); y += 6; };
  const para = (t, size = 9.5) => {
    doc.setFont('helvetica', 'normal'); doc.setFontSize(size); doc.setTextColor(40);
    const lines = doc.splitTextToSize(clean(t), W - 2 * M);
    ensure(lines.length * 4.6);
    doc.text(lines, M, y); y += lines.length * 4.6 + 4;
  };

  doc.setFillColor(79, 70, 229); doc.rect(0, 0, W, 4, 'F');
  doc.setFont('helvetica', 'bold'); doc.setFontSize(16); doc.setTextColor(15);
  doc.text("INDEPENDENT AUDITOR'S REPORT", W / 2, y, { align: 'center' }); y += 6;
  doc.setFont('helvetica', 'normal'); doc.setFontSize(9); doc.setTextColor(110);
  doc.text(clean(`FinAUDIT v2 · ${standard} · ${new Date(provenance.timestamp || Date.now()).toLocaleString()}`), W / 2, y, { align: 'center' }); y += 10;

  autoTable(doc, {
    startY: y, theme: 'plain', styles: { fontSize: 9, cellPadding: 1.6 },
    body: [
      ['Dataset', clean(data.filename), 'Opinion', opinion],
      ['Compliance score (graded)', `${scores.health_score}/100`, 'Binary pass score', `${scores.binary_score}/100`],
      ['Rule coverage', `${scores.coverage}%`, 'Rules pass / fail / n.a.', `${scores.rule_counts?.passed} / ${scores.rule_counts?.failed} / ${scores.rule_counts?.not_assessable}`],
      ['Rows x columns', `${data.metadata.total_rows?.toLocaleString()} x ${data.metadata.total_columns}`, 'Privacy mode', data.metadata.privacy_mode || 'standard'],
      ['Blockers', (scores.blockers || []).length ? clean(scores.blockers.join(', ')) : 'none', 'Profiling engine', `${data.metadata.engine || '-'} / ${data.metadata.detector_mode || '-'}`],
    ],
    columnStyles: { 0: { fontStyle: 'bold', textColor: 90 }, 2: { fontStyle: 'bold', textColor: 90 } },
  });
  y = doc.lastAutoTable.finalY + 8;

  heading('Opinion');
  para((OPINION_TEXT[opinion] || OPINION_TEXT.Adverse)(data.filename, scores.health_score, standard));
  heading('Basis for Opinion');
  para('Every verdict and score in this report was computed by deterministic rules over a statistical projection of the dataset; raw records were discarded inside the upload request and were never visible to any language model. Rules whose evidence is not observable in metadata are excluded from the score and disclosed as coverage. The narrative below was produced separately and mechanically cross-checked against the verdict set.');

  if (analysis.risk_assessment) { heading('Key Audit Matters'); para(analysis.risk_assessment); }
  if ((scores.blockers || []).length) {
    para(`Blocker findings (${scores.blockers.join(', ')}) concern prohibited data and force an Adverse opinion regardless of the numeric score.`, 8.5);
  }
  if (analysis.grounding) {
    const g = analysis.grounding;
    para(`Narrative verification: ${g.verified ? 'consistent with verdicts' : 'corrected by verifier'}; ${g.failing_rules_covered}% of failing rules covered; ${g.steps_dropped?.length || 0} unsupported step(s) removed; ${g.critical_injected?.length || 0} critical finding(s) added.`, 8.5);
  }

  const steps = analysis.remediation_steps || [];
  if (steps.length) {
    heading('Remediation Plan');
    autoTable(doc, {
      startY: y, theme: 'grid', headStyles: { fillColor: [40, 40, 52] }, styles: { fontSize: 8, cellPadding: 2 },
      head: [['Priority', 'Issue', 'Action', 'Rules', 'Clauses']],
      body: steps.map(s => [s.priority, clean(s.issue), clean(s.action), clean((s.rule_ids || []).join(', ')),
        clean((s.citations || []).join('; '))]),
      columnStyles: { 0: { cellWidth: 18, fontStyle: 'bold' }, 1: { cellWidth: 32 }, 3: { cellWidth: 32 }, 4: { cellWidth: 34 } },
    });
    y = doc.lastAutoTable.finalY + 8;
  }

  heading('Dimension Scores');
  autoTable(doc, {
    startY: y, theme: 'grid', headStyles: { fillColor: [40, 40, 52] }, styles: { fontSize: 8.5 },
    head: [['Dimension', 'Graded score', 'Binary score']],
    body: Object.entries(scores.dimension_scores || {}).map(([k, v]) => [k, v, scores.dimension_binary_scores?.[k]]),
  });
  y = doc.lastAutoTable.finalY + 8;

  heading('Supplemental Evidence: Rule Breakdown');
  autoTable(doc, {
    startY: y, theme: 'grid', headStyles: { fillColor: [40, 40, 52] }, styles: { fontSize: 7.5, cellPadding: 1.6 },
    head: [['Rule', 'Status', 'Wt', 'Score', 'Evidence', 'Observation']],
    body: Object.entries(scores.rule_results).map(([k, r]) => [
      k, r.assessable === false ? 'N/A' : r.passed ? 'PASS' : 'FAIL', r.weight,
      r.score === null ? '-' : `${Math.round(r.score)}%`, r.evidence, clean(r.details),
    ]),
    columnStyles: { 0: { cellWidth: 46 }, 1: { cellWidth: 13, fontStyle: 'bold' }, 2: { cellWidth: 9 }, 3: { cellWidth: 13 }, 4: { cellWidth: 20 } },
    didParseCell: (c) => {
      if (c.section === 'body' && c.column.index === 1) {
        c.cell.styles.textColor = c.cell.raw === 'PASS' ? [0, 128, 60] : c.cell.raw === 'FAIL' ? [200, 0, 0] : [110, 110, 110];
      }
    },
  });
  y = doc.lastAutoTable.finalY + 10;

  heading('Responsibilities');
  para("Management is responsible for the data and its governance. The auditor's responsibility is to express an opinion on the structural compliance posture of the dataset as observable from metadata; this is not a legal opinion and does not cover organisational controls.", 8.5);

  ensure(48);
  y += 4;
  const verifyUrl = `${window.location.origin}/#verify=${provenance.fingerprint}`;
  try {
    const qr = await QRCode.toDataURL(verifyUrl, { margin: 0, width: 220 });
    doc.addImage(qr, 'PNG', W - M - 30, y - 2, 30, 30);
    doc.setFont('helvetica', 'normal'); doc.setFontSize(6.5); doc.setTextColor(110);
    doc.text('Scan to verify', W - M - 15, y + 31, { align: 'center' });
  } catch { /* QR optional */ }
  doc.setDrawColor(120); doc.line(M, y, M + 70, y); y += 5;
  doc.setFont('times', 'italic'); doc.setFontSize(12); doc.setTextColor(20); doc.text('FinAUDIT Automated Systems', M, y); y += 8;
  doc.setFont('courier', 'normal'); doc.setFontSize(7); doc.setTextColor(90);
  [`Fingerprint (SHA-256): ${provenance.fingerprint}`, `Signature: RSA-PSS-SHA256, key id ${provenance.key_id}`,
    `Ledger entry #${provenance.ledger_seq}: ${provenance.ledger_entry_hash}`, `Verify: ${verifyUrl}`].forEach(l => {
    doc.text(clean(l), M, y); y += 3.8;
  });

  const pages = doc.internal.getNumberOfPages();
  for (let i = 1; i <= pages; i += 1) {
    doc.setPage(i); doc.setFont('helvetica', 'normal'); doc.setFontSize(7.5); doc.setTextColor(140);
    doc.text(`Page ${i} of ${pages}`, W - M, H - 8, { align: 'right' });
    doc.text(clean(`${data.filename} · ${standard}`), M, H - 8);
  }
  doc.save(`FinAUDIT_Report_${standard.replace(/\W+/g, '_')}_${new Date().toISOString().split('T')[0]}.pdf`);
};
