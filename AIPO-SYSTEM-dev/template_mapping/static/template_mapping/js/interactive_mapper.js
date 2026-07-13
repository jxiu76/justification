(function () {
  'use strict';

  console.log('[Mapper] interactive_mapper.js loaded');

  var configEl = document.getElementById('mapper-config');
  var cfg = configEl ? JSON.parse(configEl.textContent) : {};

  console.log('[Mapper] cfg:', cfg);

  // ── Small helper: attach a listener only if the element actually exists ───
  // This is the key fix. Before, `document.getElementById(id).addEventListener(...)`
  // would throw "Cannot read properties of null" and kill ALL script execution
  // below it if any single ID was missing/mismatched with the HTML. Now a
  // missing element just logs a warning and the rest of the script keeps running.
  function on(id, event, handler) {
    var el = document.getElementById(id);
    if (!el) {
      console.warn('[Mapper] #' + id + ' not found in DOM — listener not attached (' + event + ')');
      return null;
    }
    el.addEventListener(event, handler);
    return el;
  }

  // ── Shared leave-guard + toast + modal helpers ─────────────────────────────
  // Hoisted above the step-specific blocks so BOTH the 'form' step and the
  // 'preview' step can warn the user before they navigate away with unsaved
  // work. The leaveWarningModal element itself lives in interactive_mapper.html
  // at the top level (outside the {% if step == ... %} blocks), so it's always
  // present in the DOM regardless of which step is active.
  var templateSaved = false;
  var allowLeave = false;
  var pendingBackNavigation = false;

  function showSiteToast(title, text, type) {
    var toast = document.getElementById('siteToast');
    var toastTitle = document.getElementById('siteToastTitle');
    var toastText = document.getElementById('siteToastText');
    var toastIcon = document.getElementById('siteToastIcon');
    if (!toast || !toastTitle || !toastText) return;

    toastTitle.textContent = title || 'Notice';
    toastText.textContent = text || '';
    toast.classList.remove('toast-error', 'toast-success');
    toast.classList.add(type === 'error' ? 'toast-error' : 'toast-success');
    if (toastIcon) toastIcon.textContent = type === 'error' ? '!' : '✓';
    toast.classList.add('active');
    setTimeout(function () { toast.classList.remove('active'); }, 2200);
  }

  function closeAllMapperModals() {
    // Prevents the leave-warning from stacking on top of a still-open
    // Add Custom Field / Edit Field popup.
    document.querySelectorAll('.mapper-modal-backdrop.active').forEach(function (m) {
      m.classList.remove('active');
    });
  }

  function openLeaveWarning() {
    closeAllMapperModals();
    var modal = document.getElementById('leaveWarningModal');
    if (modal) modal.classList.add('active');
  }

  function closeLeaveWarning() {
    var modal = document.getElementById('leaveWarningModal');
    if (modal) modal.classList.remove('active');
  }

  function setupLeaveGuard(listUrl) {
    if (window.__mapperLeaveGuardReady) return;
    window.__mapperLeaveGuardReady = true;
    history.pushState({ mapperGuard: true }, '', location.href);

    window.addEventListener('popstate', function () {
      if (!templateSaved && !allowLeave) {
        pendingBackNavigation = true;
        openLeaveWarning();
        history.pushState({ mapperGuard: true }, '', location.href);
      }
    });

    // Any genuine <form> submit on the page (e.g. "Preview Sheet →", the
    // switchTab helper, or "Confirm Template") counts as intentional forward
    // progress, not "leaving" — so don't block it with beforeunload.
    document.addEventListener('submit', function () {
      allowLeave = true;
    }, true);

    on('stayOnMapperBtn', 'click', function () {
      pendingBackNavigation = false;
      closeLeaveWarning();
    });

    on('leaveMapperBtn', 'click', function () {
      allowLeave = true;
      closeLeaveWarning();
      if (pendingBackNavigation) history.go(-2);
      else window.location.href = listUrl || '/';
    });
  }

  // ── Form step ──────────────────────────────────────────────────────────────

  window.addEventListener('pageshow', function (event) {
    if (event.persisted) {
        // Page was restored from bfcache instead of freshly requested.
        // Force a real reload so Django re-renders the correct step from scratch,
        // instead of leaving stale DOM (old preview markup, relocated modals, etc.)
        // sitting alongside newly-loaded content.
        window.location.reload();
    }
  });

  if (cfg.step === 'form') {
    console.log('[Mapper] Initialising form step. tabsUrl:', cfg.tabsUrl);

    var urlInput   = document.getElementById('sheetUrlInput');
    var tabSelect  = document.getElementById('tabSelect');
    var statusSpan = document.getElementById('tabsStatus');
    var loadBtn    = document.getElementById('loadTabsBtn');
    var fileFormat = document.getElementById('fileFormatSelect');
    var tabCont    = document.getElementById('tabContainer');
    var submitBtn  = document.getElementById('submitBtn');

    function updateSubmitButtonState() {
        if (!submitBtn) return;

        var isDoc = fileFormat && fileFormat.value === 'doc';
        var hasUrl = urlInput && urlInput.value.trim() !== '';
        var hasTab = tabSelect && tabSelect.value.trim() !== '';

        submitBtn.disabled = isDoc ? !hasUrl : !(hasUrl && hasTab);
    }

    console.log('[Mapper] DOM elements:', { urlInput: urlInput, tabSelect: tabSelect, statusSpan: statusSpan, loadBtn: loadBtn });

    if (!loadBtn) {
      console.error('[Mapper] #loadTabsBtn not found — event listener not attached.');
      return;
    }

    setupLeaveGuard(cfg.listUrl || '/');

    if (fileFormat) {
      fileFormat.addEventListener('change', function (e) {
        var isDoc = e.target.value === 'doc';
        if (tabCont) tabCont.style.display = isDoc ? 'none' : 'block';
        if (loadBtn) loadBtn.style.display = isDoc ? 'none' : 'block';
        if (submitBtn) submitBtn.innerHTML = isDoc ? 'Preview Doc' : 'Preview Sheet';
      });
      fileFormat.dispatchEvent(new Event('change'));
      updateSubmitButtonState();
    }

    if (urlInput) {
        urlInput.addEventListener('input', updateSubmitButtonState);
    }

    if (tabSelect) {
        tabSelect.addEventListener('change', updateSubmitButtonState);
    }

    loadBtn.addEventListener('click', function () {
      var url = urlInput ? urlInput.value.trim() : '';
      if (!url) {
        if (statusSpan) statusSpan.textContent = 'Paste a sheet URL first.';
        return;
      }
      if (statusSpan) statusSpan.textContent = 'Loading tabs…';
      loadBtn.disabled = true;
      var fetchUrl = cfg.tabsUrl + '?sheet_url=' + encodeURIComponent(url);

      fetch(fetchUrl)
        .then(function (r) { return r.json(); })
        .then(function (data) {
          loadBtn.disabled = false;
          if (data.error) {
            if (statusSpan) statusSpan.textContent = 'Error: ' + data.error;
            return;
          }
          if (tabSelect) {
            tabSelect.innerHTML = '';
            data.tabs.forEach(function (tab) {
              var opt = document.createElement('option');
              opt.value = tab; opt.textContent = tab;
              tabSelect.appendChild(opt);
            });
          }
          if (statusSpan) statusSpan.textContent = data.tabs.length + ' tab(s) found.';
          updateSubmitButtonState();
        })
        .catch(function (err) {
          console.error('[Mapper] Fetch error:', err);
          loadBtn.disabled = false;
          if (statusSpan) statusSpan.textContent = 'Request failed.';
        });
    });
  }

  // ── Preview step ───────────────────────────────────────────────────────────
  if (cfg.step === 'preview') {

  document.querySelectorAll('.mapper-modal-backdrop, .custom-modal-backdrop').forEach(function (m) {
    document.body.appendChild(m);
  });

  var EXISTING    = cfg.existing   || {};
  var sheetDataJsonElement = document.getElementById('sheet-data-json');
  var SHEET_DATA  = sheetDataJsonElement && sheetDataJsonElement.textContent.trim() ? JSON.parse(sheetDataJsonElement.textContent) : null;
  var CSRF_TOKEN  = cfg.csrfToken  || '';
  var MAPPING_ID  = (cfg.mappingId != null) ? cfg.mappingId : null;
  var LIST_URL    = cfg.listUrl    || '/';
  var TMETA       = cfg.sheetMeta  || {};
  var IS_DOC      = TMETA.file_format === 'doc';

  function markTemplateSavedAndRedirect(redirectUrl) {
    templateSaved = true;
    allowLeave = true;
    showSiteToast('Template saved', 'Your template mapping has been saved successfully.', 'success');
    setTimeout(function () { window.location.href = redirectUrl || LIST_URL; }, 900);
  }

  var fields_list    = [];
  var field_mappings = {};
  var range_tracking = {};
  var active_field   = null;

  function columnLetterToIndex(letter) {
    var idx = 0;
    for (var i = 0; i < letter.length; i++) idx = idx * 26 + (letter.charCodeAt(i) - 64);
    return idx - 1;
  }

  function indexToColumnLetter(index) {
    var letter = '', n = index + 1;
    while (n > 0) { n -= 1; letter = String.fromCharCode(65 + (n % 26)) + letter; n = Math.floor(n / 26); }
    return letter;
  }

  function constructRange(startRef, endRef) {
    var sm = startRef.match(/([A-Z]+)(\d+)/);
    var em = endRef.match(/([A-Z]+)(\d+)/);
    if (!sm || !em) return startRef + ':' + endRef;
    var minCol = Math.min(columnLetterToIndex(sm[1]), columnLetterToIndex(em[1]));
    var maxCol = Math.max(columnLetterToIndex(sm[1]), columnLetterToIndex(em[1]));
    var minRow = Math.min(parseInt(sm[2], 10), parseInt(em[2], 10));
    var maxRow = Math.max(parseInt(sm[2], 10), parseInt(em[2], 10));
    return indexToColumnLetter(minCol) + minRow + ':' + indexToColumnLetter(maxCol) + maxRow;
  }

  function getRefsInRange(rangeStr) {
    var parts = rangeStr.split(':');
    if (parts.length !== 2) return [rangeStr];
    var sm = parts[0].match(/([A-Z]+)(\d+)/);
    var em = parts[1].match(/([A-Z]+)(\d+)/);
    if (!sm || !em) return [];
    var minCol = Math.min(columnLetterToIndex(sm[1]), columnLetterToIndex(em[1]));
    var maxCol = Math.max(columnLetterToIndex(sm[1]), columnLetterToIndex(em[1]));
    var minRow = Math.min(parseInt(sm[2], 10), parseInt(em[2], 10));
    var maxRow = Math.max(parseInt(sm[2], 10), parseInt(em[2], 10));
    var refs = [];
    for (var r = minRow; r <= maxRow; r++)
      for (var c = minCol; c <= maxCol; c++)
        refs.push(indexToColumnLetter(c) + r);
    return refs;
  }

  function esc(str) {
    return String(str)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function renderSheetTable(sheetData) {
    var table = document.getElementById('sheet-preview-table');
    if (!table || !sheetData) return;
    table.innerHTML = '';

    var colgroup = document.createElement('colgroup');
    sheetData.columns.forEach(function (col) {
      var el = document.createElement('col');
      el.style.width = col.pixelWidth + 'px';
      colgroup.appendChild(el);
    });
    table.appendChild(colgroup);

    var coveredCells = new Set();
    sheetData.mergedRanges.forEach(function (m) {
      for (var r = m.startRow; r < m.endRow; r++)
        for (var c = m.startCol; c < m.endCol; c++) {
          var ref = indexToColumnLetter(c) + (r + 1);
          if (ref !== m.topLeftRef) coveredCells.add(ref);
        }
    });

    var mergeByRef = {};
    sheetData.mergedRanges.forEach(function (m) { mergeByRef[m.topLeftRef] = m; });

    sheetData.rows.forEach(function (row) {
      var tr = document.createElement('tr');
      tr.style.height = row.height + 'px';
      row.cells.forEach(function (cell) {
        if (coveredCells.has(cell.ref)) return;
        var td = document.createElement('td');
        td.dataset.ref = cell.ref;
        td.textContent = cell.value || '';
        var merge = mergeByRef[cell.ref];
        if (merge) {
          td.colSpan = merge.endCol - merge.startCol;
          td.rowSpan = merge.endRow - merge.startRow;
        }
        tr.appendChild(td);
      });
      table.appendChild(tr);
    });
  }

  function applyHighlights() {
    document.querySelectorAll('#sheet-preview-table td, .doc-tag').forEach(function (el) {
      el.style.background = (el.classList.contains('doc-tag') ? '#e8eaed' : '');
      el.style.outline    = '';
    });

    Object.entries(field_mappings).forEach(function (entry) {
      var m = entry[1];
      var refs = m.range ? getRefsInRange(m.range) : (m.cell ? [m.cell] : []);
      refs.forEach(function (ref) {
        var td = document.querySelector('#sheet-preview-table td[data-ref="' + ref + '"], .doc-tag[data-ref="' + ref + '"]');
        if (td) { td.style.background = 'rgba(26,115,232,0.18)'; td.style.outline = '2px solid #1a73e8'; }
      });
    });

    if (active_field && range_tracking[active_field]) {
      var td = document.querySelector(
        '#sheet-preview-table td[data-ref="' + range_tracking[active_field].startCell + '"]'
      );
      if (td) { td.style.background = 'rgba(249,171,0,0.45)'; td.style.outline = '2px solid #f9ab00'; }
    }
  }

  function renderFieldsList() {
    var list = document.getElementById('fields-list');
    if (!list) return;
    list.innerHTML = '';

    if (fields_list.length === 0) {
      list.innerHTML = '<p style="color:#9aa0a6;font-size:12px;margin:8px 4px;">No fields yet. Add a custom field above.</p>';
      return;
    }

    fields_list.forEach(function (field) {
      var mapping    = field_mappings[field.key];
      var isActive   = (field.key === active_field);
      var mappingRef = mapping ? (mapping.range || mapping.cell || '') : '';
      var typeBadge  = (field.type === 'table_column' || field.type === 'table') ? ' (range)' : '';

      var div = document.createElement('div');
      div.className = 'field-item' + (isActive ? ' active' : '') + (mapping ? ' mapped' : '');

      div.innerHTML =
        '<div class="field-name-area" data-key="' + esc(field.key) + '">' +
          (mapping ? '<span class="check-mark">✓</span>' : '') +
          '<span class="field-name">' + esc(field.name) + '</span>' +
          '<span class="field-type-badge">' + esc(typeBadge) + '</span>' +
        '</div>' +
        (mappingRef ? '<span class="field-cell-ref">' + esc(mappingRef) + '</span>' : '') +
        '<div class="field-actions">' +
          '<button class="rename-btn" data-key="' + esc(field.key) + '" title="Rename">✎</button>' +
          '<button class="delete-btn" data-key="' + esc(field.key) + '" title="Delete">×</button>' +
        '</div>';

      div.querySelector('.field-name-area').addEventListener('click', function () { selectField(field.key); });
      div.querySelector('.rename-btn').addEventListener('click', function (e) { e.stopPropagation(); openRenameModal(field.key); });
      
      // Fixed: This now references your custom warning pop-up at the bottom instead of bypassing it
      div.querySelector('.delete-btn').addEventListener('click', function (e) { 
        e.stopPropagation(); 
        if (window.requestDeleteField) {
          window.requestDeleteField(field.key); 
        }
      });

      list.appendChild(div);
    });
  }

  function selectField(fieldKey) {
    if (active_field !== fieldKey && range_tracking[active_field]) {
      delete range_tracking[active_field];
    }

    active_field = fieldKey;
    var field = fields_list.find(function (f) { return f.key === fieldKey; });
    var isRange = field && (field.type === 'table_column' || field.type === 'table');
    var hint = document.getElementById('mapping-hint');
    var table = document.getElementById('sheet-preview-table');
    var docTags = document.getElementById('doc-tags-container');

    if (field && hint) {
      hint.textContent = isRange && !IS_DOC
        ? '↕ ' + field.name + ': click start cell, then end cell'
        : '→ ' + field.name + ': click the ' + (IS_DOC ? 'tag' : 'cell') + ' to map';
      if (table) table.classList.add('active-field');
      if (docTags) docTags.classList.add('active-field');
    }

    renderFieldsList();
    applyHighlights();
  }

  // Exposed inside the inner scope so your pop-up can securely execute deletions
  window._executeActualFieldDeletion = function (fieldKey) {
    var field = fields_list.find(function (f) { return f.key === fieldKey; });
    if (!field) return;

    fields_list = fields_list.filter(function (f) { return f.key !== fieldKey; });
    delete field_mappings[fieldKey];
    delete range_tracking[fieldKey];

    if (active_field === fieldKey) {
      active_field = null;
      var table = document.getElementById('sheet-preview-table');
      if (table) table.classList.remove('active-field');
      var docTags = document.getElementById('doc-tags-container');
      if (docTags) docTags.classList.remove('active-field');
      var hint = document.getElementById('mapping-hint');
      if (hint) hint.textContent = '↖ Select a field on the left, then click a ' + (IS_DOC ? 'tag' : 'cell') + ' to map';
    }

    renderFieldsList();
    updateMappedSummary();
    applyHighlights();
  };

  function openRenameModal(fieldKey) {
    var field = fields_list.find(function (f) { return f.key === fieldKey; });
    if (!field) return;
    var modal = document.getElementById('rename-field-modal');
    var input = document.getElementById('rename-field-input');
    var typeSelect = document.getElementById('rename-field-type');
    if (!modal || !input) return;
    input.value = field.name;
    if (typeSelect) typeSelect.value = field.type || 'text';
    modal.dataset.fieldKey = fieldKey;
    modal.classList.add('active');
    setTimeout(function () { input.focus(); input.select(); }, 50);
  }

  function saveRenameField() {
    var modal    = document.getElementById('rename-field-modal');
    if (!modal) return;
    var fieldKey = modal.dataset.fieldKey;
    var nameInput = document.getElementById('rename-field-input');
    var typeInput = document.getElementById('rename-field-type');
    var newName  = nameInput ? nameInput.value.trim() : '';
    var newType  = typeInput ? typeInput.value : 'text';
    if (!newName) { alert('Field name cannot be empty.'); return; }
    var field = fields_list.find(function (f) { return f.key === fieldKey; });
    if (field) {
      field.name = newName;
      field.type = newType;
      if (field_mappings[fieldKey]) {
        field_mappings[fieldKey].type = newType;
        if (newType === 'table_column' || newType === 'table') delete field_mappings[fieldKey].cell;
        else delete field_mappings[fieldKey].range;
      }
    }
    modal.classList.remove('active');
    renderFieldsList();
    updateMappedSummary();
    applyHighlights();
  }

  on('rename-field-save', 'click', saveRenameField);
  on('rename-field-cancel', 'click', function () {
    var modal = document.getElementById('rename-field-modal');
    if (modal) modal.classList.remove('active');
  });
  on('rename-field-input', 'keydown', function (e) {
    if (e.key === 'Enter') saveRenameField();
    if (e.key === 'Escape') {
      var modal = document.getElementById('rename-field-modal');
      if (modal) modal.classList.remove('active');
    }
  });

  on('add-custom-field-btn', 'click', function () {
    var nameEl = document.getElementById('custom-field-name');
    var typeEl = document.getElementById('custom-field-type');
    var modal = document.getElementById('custom-field-modal');
    if (nameEl) nameEl.value = '';
    if (typeEl) typeEl.value = 'text';
    if (modal) modal.classList.add('active');
    setTimeout(function () { if (nameEl) nameEl.focus(); }, 50);
  });

  function saveCustomField() {
    var nameEl = document.getElementById('custom-field-name');
    var typeEl = document.getElementById('custom-field-type');
    var modal = document.getElementById('custom-field-modal');
    var name = nameEl ? nameEl.value.trim() : '';
    var type = typeEl ? typeEl.value : 'text';
    if (!name) { alert('Field name cannot be empty.'); return; }

    var baseKey = name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'field';
    var key = baseKey, counter = 1;
    while (fields_list.find(function (f) { return f.key === key; })) {
      key = baseKey + '_' + counter++;
    }

    fields_list.push({ key: key, name: name, type: type, custom: true });
    if (modal) modal.classList.remove('active');
    renderFieldsList();
    selectField(key);
  }

  on('custom-field-save', 'click', saveCustomField);
  on('custom-field-cancel', 'click', function () {
    var modal = document.getElementById('custom-field-modal');
    if (modal) modal.classList.remove('active');
  });
  on('custom-field-name', 'keydown', function (e) {
    if (e.key === 'Enter') saveCustomField();
    if (e.key === 'Escape') {
      var modal = document.getElementById('custom-field-modal');
      if (modal) modal.classList.remove('active');
    }
  });

  // Click backdrop to close any modal
  document.querySelectorAll('.mapper-modal-backdrop, .custom-modal-backdrop').forEach(function (modal) {
    modal.addEventListener('click', function (e) {
      if (e.target === modal) modal.classList.remove('active');
    });
  });

  var mappingArea = document.querySelector('.scrollable');
  if (mappingArea) {
    mappingArea.addEventListener('click', function (e) {
      var target = e.target.closest('td') || e.target.closest('.doc-tag');
      if (!target || !target.dataset.ref) return;

      var cellRef = target.dataset.ref;

      if (!active_field) {
        var next = fields_list.find(function (f) { return !field_mappings[f.key]; });
        if (next) selectField(next.key);
        return;
      }

      var field   = fields_list.find(function (f) { return f.key === active_field; });
      var isRange = field && (field.type === 'table_column' || field.type === 'table') && !IS_DOC;
      var hint    = document.getElementById('mapping-hint');

      if (isRange) {
        if (!range_tracking[active_field]) {
          range_tracking[active_field] = { startCell: cellRef };
          applyHighlights();
          if (hint) hint.textContent = (field ? field.name : active_field) + ' start: ' + cellRef + ' — now click the end cell';
        } else {
          var range = constructRange(range_tracking[active_field].startCell, cellRef);
          delete range_tracking[active_field];
          field_mappings[active_field] = { range: range, type: field ? field.type : 'table_column' };
          if (hint) hint.textContent = '✓ ' + (field ? field.name : active_field) + ' → ' + range;
          renderFieldsList();
          updateMappedSummary();
          applyHighlights();
          _advanceToNext(active_field);
        }
      } else {
        field_mappings[active_field] = { cell: cellRef, type: field ? field.type : 'text' };
        if (hint) hint.textContent = '✓ ' + (field ? field.name : active_field) + ' → ' + cellRef;
        renderFieldsList();
        updateMappedSummary();
        applyHighlights();
        _advanceToNext(active_field);
      }
    });
  }

  function _advanceToNext(prevKey) {
    var next = fields_list.find(function (f) { return f.key !== prevKey && !field_mappings[f.key]; });
    if (next) {
      setTimeout(function () { selectField(next.key); }, 250);
    } else {
      active_field = null;
      var table = document.getElementById('sheet-preview-table');
      if (table) table.classList.remove('active-field');
      var docTags = document.getElementById('doc-tags-container');
      if (docTags) docTags.classList.remove('active-field');
    }
  }

  function updateMappedSummary() {
    var tbody    = document.getElementById('mapped-summary-body');
    var note     = document.getElementById('confirm-note');
    if (!tbody) return;
    var mappedKs = Object.keys(field_mappings);
    tbody.innerHTML = '';

    mappedKs.forEach(function (key) {
      var m     = field_mappings[key];
      var field = fields_list.find(function (f) { return f.key === key; });
      if (!field) return;
      var ref = m.range || m.cell || '';
      var tr  = document.createElement('tr');
      tr.innerHTML =
        '<td>' + esc(field.name) + '</td>' +
        '<td>' + esc(ref) + '</td>' +
        '<td>' + esc(m.type || '') + '</td>' +
        '<td><button class="summary-delete-btn" data-key="' + esc(key) + '" title="Remove">×</button></td>';
      tbody.appendChild(tr);
    });

    if (note) {
      note.textContent = mappedKs.length > 0
        ? mappedKs.length + ' of ' + fields_list.length + ' field(s) mapped.'
        : '';
    }
  }

  on('mapped-summary-body', 'click', function (e) {
    if (e.target.classList.contains('summary-delete-btn')) {
      // Fixed: Tied the summary sidebar delete buttons directly to your new warning pop-up too
      if (window.requestDeleteField) {
        window.requestDeleteField(e.target.dataset.key);
      }
    }
  });

  on('confirm-template-btn', 'click', function () {
    var mappedCount = Object.keys(field_mappings).length;
    if (mappedCount === 0) {
      showSiteToast('No fields mapped', 'Please map at least one field before saving.', 'error');
      return;
    }

    var btn = document.getElementById('confirm-template-btn');
    btn.disabled    = true;
    btn.textContent = 'Saving…';

    var payload = {
      fields:        fields_list,
      mappings:      field_mappings,
      sheet_id:      TMETA.sheet_id,
      tab_name:      TMETA.tab_name,
      template_type: TMETA.template_type,
      name:          TMETA.name,
      mapping_id:    MAPPING_ID,
      checklist_id:            TMETA.checklist_id,
      expense_requirement_id:  TMETA.expense_requirement_id,
      file_format:   TMETA.file_format,
    };

    fetch(window.location.pathname, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF_TOKEN },
      body: JSON.stringify(payload),
    })
    .then(function (r) {
      if (r.ok) return r.json();
      throw new Error('Server error ' + r.status);
    })
    .then(function (data) {
      if (data.success) markTemplateSavedAndRedirect(data.redirect_url || LIST_URL);
      else showSiteToast('Error saving template', data.error || 'Unknown error', 'error');
    })
    .catch(function (err) {
      showSiteToast('Error saving template', err.message, 'error');
    })
    .finally(function () {
      btn.disabled    = false;
      btn.textContent = 'Confirm Template';
    });
  });

  on('reset-all-btn', 'click', function () {
    if (!confirm('Reset all mappings? This cannot be undone.')) return;
    field_mappings = {};
    range_tracking = {};
    active_field   = null;
    var table = document.getElementById('sheet-preview-table');
    if (table) table.classList.remove('active-field');
    var docTags = document.getElementById('doc-tags-container');
    if (docTags) docTags.classList.remove('active-field');
    var hint = document.getElementById('mapping-hint');
    if (hint) hint.textContent = '↖ Select a field on the left, then click a ' + (IS_DOC ? 'tag' : 'cell') + ' to map';
    renderFieldsList();
    updateMappedSummary();
    applyHighlights();
    if (fields_list.length > 0) selectField(fields_list[0].key);
  });

  window.switchTab = function (tabName) {
    var f = document.createElement('form');
    f.method = 'POST';
    f.action = window.location.href;
    var params = {
      csrfmiddlewaretoken: CSRF_TOKEN,
      step:          'fetch',
      sheet_url:     cfg.sheetUrl     || '',
      template_type: cfg.templateType || '',
      file_format:   cfg.fileFormat   || 'sheet',
      tab_name:      tabName,
      name:          cfg.name         || '',
    };
    if (cfg.checklistId != null) params.checklist_id = String(cfg.checklistId);
    if (cfg.expenseRequirementId != null) params.expense_requirement_id = String(cfg.expenseRequirementId);
    Object.entries(params).forEach(function (entry) {
      var inp = document.createElement('input');
      inp.type = 'hidden'; inp.name = entry[0]; inp.value = entry[1];
      f.appendChild(inp);
    });
    allowLeave = true; // programmatic form.submit() doesn't fire a 'submit' event
    document.body.appendChild(f);
    f.submit();
  };

  document.addEventListener('DOMContentLoaded', function () {
    setupLeaveGuard(LIST_URL);

    var scrollable = document.querySelector('.scrollable');
    if (!IS_DOC && (!SHEET_DATA || !SHEET_DATA.rows || SHEET_DATA.rows.length === 0)) {
      if (scrollable) {
        scrollable.innerHTML = '<p style="padding:1rem;color:#c5221f;">Sheet data could not be loaded. Please go back and try again.</p>';
      }
      return;
    }

    if (!IS_DOC) renderSheetTable(SHEET_DATA);

    var suggestedEl = document.getElementById('suggested-fields-json');
    var suggestedRaw = suggestedEl ? JSON.parse(suggestedEl.textContent) : [];
    fields_list = suggestedRaw.map(function (f) {
      return { key: f.key, name: f.name, type: f.type || 'text', custom: f.custom || false };
    });

    if (Object.keys(EXISTING).length > 0) {
      Object.assign(field_mappings, EXISTING);
    }

    renderFieldsList();
    updateMappedSummary();
    applyHighlights();

    var first = fields_list.find(function (f) { return !field_mappings[f.key]; });
    if (first) selectField(first.key);
  });

  } // end if (cfg.step === 'preview')

}());

// ── Fixed Global references for your new modal actions ──────────────────────────
const deleteModal = document.getElementById('delete-field-warning-modal');
const deleteTargetSpan = document.getElementById('delete-field-target-name');
const cancelDeleteBtn = document.getElementById('delete-field-cancel');
const confirmDeleteBtn = document.getElementById('delete-field-confirm');

let fieldIdToDelete = null;

// Trigger this whenever a user clicks the "X" button on a custom field card
window.requestDeleteField = function(fieldKey) {
    fieldIdToDelete = fieldKey;
    if (deleteTargetSpan) {
        deleteTargetSpan.textContent = fieldKey;
    }
    if (deleteModal) {
        // Toggle class utility matching your existing active layout rules
        deleteModal.classList.add('active'); 
    }
};

if (cancelDeleteBtn) {
    cancelDeleteBtn.addEventListener('click', () => {
        if (deleteModal) deleteModal.classList.remove('active');
        fieldIdToDelete = null;
    });
}

if (confirmDeleteBtn) {
    confirmDeleteBtn.addEventListener('click', () => {
        if (fieldIdToDelete) {
            // Securely hands execution back inside the preview data framework loop execution
            if (window._executeActualFieldDeletion) {
                window._executeActualFieldDeletion(fieldIdToDelete);
            }
            
            if (deleteModal) deleteModal.classList.remove('active');
            fieldIdToDelete = null;
        }
    });
}