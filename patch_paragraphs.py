"""Apply paragraph insert/delete feature to corpus.html."""
import pathlib

path = pathlib.Path(__file__).resolve().parent / "corpus.html"
raw_bytes = path.read_bytes()

# Helper: apply one replacement
def replace(raw, old_str, new_str, label):
    old_b = old_str.encode("utf-8")
    new_b = new_str.encode("utf-8")
    if old_b not in raw:
        idx = raw.find(old_b[:60])
        ctx = raw[max(0,idx-20):idx+80] if idx >= 0 else b"NOT FOUND"
        raise SystemExit(f"{label}: NOT FOUND near {ctx}")
    return raw.replace(old_b, new_b, 1)

raw = raw_bytes
count = 0

# ===========================================================================
# 1. CSS additions — before </style>
# ===========================================================================
css_new = """/* Insert-between rows */
.insert-between {
  display: flex; align-items: center; height: 20px;
  margin: -4px 0; opacity: 0;
  transition: opacity 0.15s ease; cursor: default;
}
.insert-between:hover,
#paragraph-list.show-inserts .insert-between { opacity: 1; }
.insert-line { flex: 1; height: 1px; background: #e2e8f0; transition: background 0.15s ease; }
.insert-between:hover .insert-line { background: #818cf8; }
.insert-btn {
  width: 22px; height: 22px; border-radius: 50%;
  background: white; border: 1.5px solid #e2e8f0;
  color: #94a3b8; font-size: 16px; line-height: 1;
  display: flex; align-items: center; justify-content: center;
  flex-shrink: 0; cursor: pointer; padding: 0; margin: 0 8px;
  transition: all 0.15s ease;
}
.insert-between:hover .insert-btn {
  border-color: #6366f1; color: #6366f1;
  box-shadow: 0 0 0 3px rgba(99,102,241,.15);
}

/* Delete paragraph button */
.paragraph-card .delete-para-btn {
  opacity: 0; width: 22px; height: 22px; border-radius: 50%;
  background: transparent; border: none;
  color: #94a3b8; font-size: 16px; line-height: 1;
  cursor: pointer; display: flex; align-items: center;
  justify-content: center; flex-shrink: 0; padding: 0;
  transition: all 0.15s ease; margin-left: 4px;
}
.paragraph-card:hover .delete-para-btn { opacity: 1; }
.delete-para-btn:hover { background: #fef2f2; color: #ef4444; }

/* Empty paragraph placeholder */
.paragraph-card-empty { border-style: dashed; border-color: #cbd5e1; background: #fafbfc; }
.paragraph-card-empty:hover { border-color: #94a3b8; }
.empty-placeholder {
  font-size: 11px; color: #94a3b8;
  text-align: center; padding: 12px 16px;
  border: 1px dashed #e2e8f0; border-radius: 8px; font-style: italic;
}

"""
raw = replace(raw, "</style>", css_new + "</style>", "CSS")
count += 1
print(f"  {count}. CSS added")

# ===========================================================================
# 2. renderParagraphCard: add delete button after count span
# ===========================================================================
old2 = "  header.appendChild(count);\r\n  card.appendChild(header);"
new2 = """  header.appendChild(count);

  // Delete paragraph button
  var delBtn = document.createElement('button');
  delBtn.className = 'delete-para-btn';
  delBtn.textContent = '\\u00D7';
  delBtn.title = '删除段落';
  delBtn.setAttribute('data-action', 'delete-paragraph');
  delBtn.setAttribute('data-para-index', p.paragraph_index);
  header.appendChild(delBtn);

  card.appendChild(header);"""
raw = replace(raw, old2, new2, "delete button")
count += 1
print(f"  {count}. Delete button added")

# ===========================================================================
# 3. renderParagraphCard: empty placeholder
# ===========================================================================
old3 = "    card.appendChild(entriesContainer);\r\n  }\r\n\r\n  return card;"
new3 = """    card.appendChild(entriesContainer);
  } else {
    // Empty paragraph placeholder
    var emptyDiv = document.createElement('div');
    emptyDiv.className = 'empty-placeholder';
    emptyDiv.textContent = '空段落 — 拖入相邻段落的句子';
    card.appendChild(emptyDiv);
    card.classList.add('paragraph-card-empty');
  }

  return card;"""
raw = replace(raw, old3, new3, "empty placeholder")
count += 1
print(f"  {count}. Empty placeholder added")

# ===========================================================================
# 4. Replace refreshParagraphCards
# ===========================================================================
old4 = """// ═══ WORKBENCH: Refresh paragraph cards from in-memory cache ═══
function refreshParagraphCards() {
  var container = document.getElementById('paragraph-list');
  container.innerHTML = '';
  var data = workbenchDetailCache.data;
  if (!data || !data.paragraphs || data.paragraphs.length === 0) {
    container.appendChild(createEmptyMsg('暂无段落数据'));
    return;
  }
  data.paragraphs.forEach(function(p) {
    // Skip empty paragraphs (all sentences dragged away)
    if (!p.sentences || p.sentences.length === 0) return;
    container.appendChild(renderParagraphCard(p));
  });
  if (container.children.length === 0) {
    container.appendChild(createEmptyMsg('暂无段落数据'));
  }
}"""

new4 = """// ═══ WORKBENCH: Refresh paragraph cards from in-memory cache ═══
function refreshParagraphCards() {
  var container = document.getElementById('paragraph-list');
  container.innerHTML = '';
  var data = workbenchDetailCache.data;
  if (!data || !data.paragraphs || data.paragraphs.length === 0) {
    container.appendChild(createEmptyMsg('暂无段落数据'));
    return;
  }
  // Render all paragraphs (including empty ones)
  data.paragraphs.forEach(function(p) {
    container.appendChild(renderParagraphCard(p));
  });

  // Interleave insert-between rows
  var cards = container.querySelectorAll('.paragraph-card');
  if (cards.length > 0) {
    // Top insert (before first card)
    var topInsert = createInsertBetween(0);
    container.insertBefore(topInsert, cards[0]);

    // Between cards
    for (var i = 0; i < cards.length - 1; i++) {
      var cardParaIndex = parseInt(cards[i].getAttribute('data-para-index'));
      var betweenInsert = createInsertBetween(cardParaIndex);
      container.insertBefore(betweenInsert, cards[i + 1]);
    }

    // Bottom insert (after last card)
    var lastParaIndex = parseInt(cards[cards.length - 1].getAttribute('data-para-index'));
    var bottomInsert = createInsertBetween(lastParaIndex);
    container.appendChild(bottomInsert);
  }

  // Empty check: count only .paragraph-card elements
  if (container.querySelectorAll('.paragraph-card').length === 0) {
    container.appendChild(createEmptyMsg('暂无段落数据'));
  }
}"""
raw = replace(raw, old4, new4, "refreshParagraphCards")
count += 1
print(f"  {count}. refreshParagraphCards replaced")

# ===========================================================================
# 5. New functions after updateParagraphTimes
# ===========================================================================
old5 = """  p.start_time = minStart;\r\n  p.end_time = maxEnd;\r\n}"""
new5 = """  p.start_time = minStart;
  p.end_time = maxEnd;
}

// ═══ WORKBENCH: Renumber paragraphs ════════════════
function renumberParagraphs() {
  var data = workbenchDetailCache.data;
  if (!data || !data.paragraphs) return;
  data.paragraphs.forEach(function(p, i) {
    p.paragraph_index = i + 1;
  });
}

// ═══ WORKBENCH: Create insert-between row ═════════
function createInsertBetween(afterParaIndex) {
  var row = document.createElement('div');
  row.className = 'insert-between';
  row.setAttribute('data-insert-after', afterParaIndex);

  var leftLine = document.createElement('div');
  leftLine.className = 'insert-line';

  var btn = document.createElement('button');
  btn.className = 'insert-btn';
  btn.textContent = '+';
  btn.title = '在此插入新段落';
  btn.setAttribute('data-action', 'insert-paragraph');
  btn.setAttribute('data-insert-after', afterParaIndex);

  var rightLine = document.createElement('div');
  rightLine.className = 'insert-line';

  row.appendChild(leftLine);
  row.appendChild(btn);
  row.appendChild(rightLine);
  return row;
}

// ═══ WORKBENCH: Insert paragraph after index ══════
function insertParagraphAfter(paraIndex) {
  var data = workbenchDetailCache.data;
  if (!data) return;

  // Handle empty paragraphs array
  if (!data.paragraphs || data.paragraphs.length === 0) {
    data.paragraphs = [{
      id: null, paragraph_index: 1, start_time: 0, end_time: 0, sentences: []
    }];
    renumberParagraphs();
    refreshParagraphCards();
    if (workbenchSelectedVideoId) saveDraft(workbenchSelectedVideoId);
    return;
  }

  // Find insertion array index
  var insertAt = 0;
  for (var i = 0; i < data.paragraphs.length; i++) {
    if (data.paragraphs[i].paragraph_index === paraIndex) {
      insertAt = i + 1;
      break;
    }
  }

  var newPara = {
    id: null,
    paragraph_index: -1,
    start_time: 0,
    end_time: 0,
    sentences: []
  };

  data.paragraphs.splice(insertAt, 0, newPara);
  renumberParagraphs();
  refreshParagraphCards();

  if (workbenchSelectedVideoId) saveDraft(workbenchSelectedVideoId);

  // Flash the new card
  var newIndex = insertAt + 1;
  setTimeout(function() {
    var newCard = document.querySelector('.paragraph-card[data-para-index="' + newIndex + '"]');
    if (newCard) {
      newCard.classList.add('flash');
      newCard.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, 50);
}

// ═══ WORKBENCH: Delete paragraph ══════════════════
function deleteParagraph(paraIndex) {
  var data = workbenchDetailCache.data;
  if (!data || !data.paragraphs) return;

  if (data.paragraphs.length <= 1) {
    showToast('⚠ 至少需要保留一个段落');
    return;
  }

  var targetIdx = -1;
  var targetPara = null;
  for (var i = 0; i < data.paragraphs.length; i++) {
    if (data.paragraphs[i].paragraph_index === paraIndex) {
      targetIdx = i;
      targetPara = data.paragraphs[i];
      break;
    }
  }
  if (!targetPara) return;

  // Move sentences to adjacent paragraph
  if (targetPara.sentences && targetPara.sentences.length > 0) {
    var destPara = null;
    if (targetIdx > 0) {
      destPara = data.paragraphs[targetIdx - 1];
    } else {
      destPara = data.paragraphs[targetIdx + 1];
    }
    if (destPara) {
      if (!destPara.sentences) destPara.sentences = [];
      if (targetIdx > 0) {
        destPara.sentences = destPara.sentences.concat(targetPara.sentences);
      } else {
        destPara.sentences = targetPara.sentences.concat(destPara.sentences);
      }
      updateParagraphTimes(destPara);
    }
  }

  data.paragraphs.splice(targetIdx, 1);
  renumberParagraphs();
  refreshParagraphCards();

  if (workbenchSelectedVideoId) saveDraft(workbenchSelectedVideoId);
}"""
raw = replace(raw, old5, new5, "new functions")
count += 1
print(f"  {count}. New functions added")

# ===========================================================================
# 6. Event delegation in drag-drop IIFE
# ===========================================================================
old6 = """  var paraList = document.getElementById('paragraph-list');
  if (!paraList) return;

  // dragover:"""
new6 = """  var paraList = document.getElementById('paragraph-list');
  if (!paraList) return;

  // Click delegation for insert/delete paragraph buttons
  paraList.addEventListener('click', function(e) {
    // Delete paragraph
    var delBtn = e.target.closest('[data-action="delete-paragraph"]');
    if (delBtn) {
      e.stopPropagation();
      var delIdx = parseInt(delBtn.getAttribute('data-para-index'));
      if (!isNaN(delIdx)) deleteParagraph(delIdx);
      return;
    }
    // Insert paragraph
    var insBtn = e.target.closest('[data-action="insert-paragraph"]');
    if (insBtn) {
      e.stopPropagation();
      var afterIdx = parseInt(insBtn.getAttribute('data-insert-after'));
      if (!isNaN(afterIdx)) insertParagraphAfter(afterIdx);
      return;
    }
  });

  // Show insert rows during drag
  paraList.addEventListener('dragenter', function(e) {
    paraList.classList.add('show-inserts');
  });
  paraList.addEventListener('dragleave', function(e) {
    if (!paraList.contains(e.relatedTarget)) {
      paraList.classList.remove('show-inserts');
    }
  });
  document.addEventListener('dragend', function() {
    paraList.classList.remove('show-inserts');
  });

  // dragover:"""
raw = replace(raw, old6, new6, "event delegation")
count += 1
print(f"  {count}. Event delegation added")

# ===========================================================================
# Write
# ===========================================================================
path.write_bytes(raw)
print(f"\nAll {count} patches applied successfully.")
