/* ============================================================
   ri-assistant.js — плавающий ИИ-виджет «ИИ-помощник 24/7»
   портала «Рядом Исполнители» (Ростов-на-Дону, Аксай, Батайск).

   Возможности:
   • 3 быстрых сценария на старте (ТЗ и цены / юр. помощь / живой админ);
   • диалог с ИИ через POST {API_BASE_URL}/api/ai/chat;
   • рекомендации свободных проверенных мастеров из каталога;
   • кнопка «Отправить это ТЗ мастерам» — открывает форму заявки (masters.html)
     и подставляет туда сгенерированное ИИ техническое задание;
   • вызов живого администратора через POST {API_BASE_URL}/api/ai/handoff.

   Все элементы изолированы префиксом .ria-, конфликтов со стилями портала нет.
   ============================================================ */
(function () {
    'use strict';

    if (window.__RI_ASSISTANT_LOADED__) return;
    window.__RI_ASSISTANT_LOADED__ = true;

    var API_BASE = (window.RI_CONFIG && window.RI_CONFIG.API_BASE_URL) || '';
    var STORAGE_KEY = 'ri_assistant_state_v1';
    var TZ_KEY = 'ri_assistant_tz';

    var state = {
        open: false,
        mode: 'general',      // general | tz | legal
        log: [],              // сообщения для отображения
        history: [],          // история для API [{role, content}]
        sessionId: '',
        busy: false,
        lastTz: null,
        lastCategory: null,
        handoffOpen: false
    };

    var els = {};

    /* ---------- Утилиты ---------- */

    function uid() {
        return 'web-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 8);
    }

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function formatText(text) {
        var html = escapeHtml(text);
        // ссылки делаем кликабельными
        html = html.replace(/(https?:\/\/[^\s<]+)/g, function (url) {
            return '<a href="' + url + '" target="_blank" rel="noopener">' + url + '</a>';
        });
        return html.replace(/\r?\n/g, '<br>');
    }

    function save() {
        try {
            window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify({
                mode: state.mode,
                log: state.log.slice(-40),
                history: state.history.slice(-20),
                sessionId: state.sessionId,
                lastTz: state.lastTz,
                lastCategory: state.lastCategory
            }));
        } catch (e) {}
    }

    function restore() {
        state.sessionId = uid();
        try {
            var raw = window.sessionStorage.getItem(STORAGE_KEY);
            if (!raw) return;
            var data = JSON.parse(raw);
            if (!data || typeof data !== 'object') return;
            if (data.sessionId) state.sessionId = data.sessionId;
            if (data.mode) state.mode = data.mode;
            if (Array.isArray(data.log)) state.log = data.log;
            if (Array.isArray(data.history)) state.history = data.history;
            state.lastTz = data.lastTz || null;
            state.lastCategory = data.lastCategory || null;
        } catch (e) {}
    }

    /* ---------- Сборка интерфейса ---------- */

    function build() {
        var root = document.createElement('div');
        root.className = 'ria-root';
        root.id = 'riAssistantRoot';
        root.innerHTML = '' +
            '<button type="button" class="ria-launcher" id="riaLauncher" aria-label="Открыть ИИ-помощника">' +
                '<span class="ria-launcher-icon" aria-hidden="true">🤖</span>' +
                '<span class="ria-launcher-text">' +
                    '<span class="ria-launcher-badge">ИИ-помощник 24/7</span>' +
                    '<span class="ria-launcher-sub">ТЗ • цены • юрист • мастера</span>' +
                '</span>' +
                '<span class="ria-launcher-dot" aria-hidden="true"></span>' +
            '</button>' +
            '<section class="ria-panel" id="riaPanel" role="dialog" aria-modal="false" aria-label="ИИ-помощник Рядом Исполнители">' +
                '<div class="ria-head">' +
                    '<div class="ria-head-avatar" aria-hidden="true">🤖</div>' +
                    '<div class="ria-head-titles">' +
                        '<div class="ria-head-title">ИИ-помощник «Рядом Исполнители»</div>' +
                        '<div class="ria-head-sub">Ростов-на-Дону • Аксай • Батайск • на связи 24/7</div>' +
                    '</div>' +
                    '<button type="button" class="ria-head-close" id="riaClose" aria-label="Закрыть чат">✕</button>' +
                '</div>' +
                '<div class="ria-body" id="riaBody"></div>' +
                '<div class="ria-foot">' +
                    '<div id="riaHandoffSlot"></div>' +
                    '<button type="button" class="ria-handoff-link" id="riaHandoffBtn">👨‍💼 Позвать живого админа</button>' +
                    '<div class="ria-input-row">' +
                        '<textarea class="ria-input" id="riaInput" rows="1" placeholder="Опишите задачу: что сделать, объём, район…"></textarea>' +
                        '<button type="button" class="ria-send" id="riaSend" aria-label="Отправить сообщение">➤</button>' +
                    '</div>' +
                    '<p class="ria-note">Ответы ИИ носят справочный характер. Цены — ориентировочные, после замера.</p>' +
                '</div>' +
            '</section>';
        document.body.appendChild(root);

        els.root = root;
        els.launcher = document.getElementById('riaLauncher');
        els.panel = document.getElementById('riaPanel');
        els.body = document.getElementById('riaBody');
        els.close = document.getElementById('riaClose');
        els.input = document.getElementById('riaInput');
        els.send = document.getElementById('riaSend');
        els.handoffBtn = document.getElementById('riaHandoffBtn');
        els.handoffSlot = document.getElementById('riaHandoffSlot');

        els.launcher.addEventListener('click', function () { setOpen(true); });
        els.close.addEventListener('click', function () { setOpen(false); });
        els.send.addEventListener('click', onSendClick);
        els.handoffBtn.addEventListener('click', function () {
            if (state.handoffOpen) {
                closeHandoffForm();
            } else {
                openHandoffForm();
            }
        });

        els.input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                onSendClick();
            }
        });
        els.input.addEventListener('input', autoGrow);

        els.body.addEventListener('click', onBodyClick);
        els.handoffSlot.addEventListener('click', onHandoffClick);
    }

    function autoGrow() {
        if (!els.input) return;
        els.input.style.height = 'auto';
        els.input.style.height = Math.min(els.input.scrollHeight, 110) + 'px';
    }

    /* ---------- Открытие / закрытие ---------- */

    function setOpen(open) {
        state.open = !!open;
        if (!els.root) return;
        els.root.classList.toggle('ria-open', state.open);
        if (state.open) {
            ensureWelcome();
            renderLog();
            scrollToBottom();
            setTimeout(function () {
                if (els.input) els.input.focus();
            }, 60);
        }
    }

    function ensureWelcome() {
        if (state.log.length) return;
        state.log.push({
            role: 'bot',
            text: '👋 Привет! Я ИИ-помощник строительного портала «Дон-Строй-Инфо» ' +
                  '(Ростов-на-Дону, Аксай, Батайск и область). Проект создан командой донских строителей ' +
                  'и предпринимателей как открытая городская площадка без наценок посредников. ' +
                  'У нас на равных представлены два сильных направления под любые задачи — от мелкого ' +
                  'ремонта до строительства частных домов, коттеджей и VIP-коммерческих объектов под ключ: ' +
                  'проверенные строительные компании портала и опытные частные мастера и бригады ' +
                  '(«Рядом Исполнители»). Подскажу цены, составлю ТЗ или позову живого администратора!\n\n' +
                  'Выберите, с чего начнём:',
            showScenarios: true
        });
        save();
    }

    /* ---------- Рендер сообщений ---------- */

    function renderLog() {
        if (!els.body) return;
        var html = '';
        for (var i = 0; i < state.log.length; i++) {
            html += renderItem(state.log[i]);
        }
        els.body.innerHTML = html;
    }

    function renderItem(item) {
        var out = '';
        if (item.role === 'user') {
            out += '<div class="ria-msg ria-msg-user"><div class="ria-bubble">' + formatText(item.text) + '</div></div>';
            return out;
        }
        out += '<div class="ria-msg ria-msg-bot"><div class="ria-bubble">' + formatText(item.text || '');
        if (item.masters && item.masters.length) {
            out += renderMasters(item.masters);
        }
        if (item.tz) {
            out += '<button type="button" class="ria-tz-send" data-tz-send="1">📨 Отправить это ТЗ мастерам</button>';
        }
        if (item.showScenarios) {
            out += renderScenarios();
        }
        out += '</div></div>';
        return out;
    }

    function renderScenarios() {
        return '' +
            '<div class="ria-scenarios">' +
                '<button type="button" class="ria-scenario" data-scenario="tz">' +
                    '<span class="ria-scenario-emoji" aria-hidden="true">📋</span>' +
                    '<span>Составить ТЗ и узнать цены в Ростове</span>' +
                '</button>' +
                '<button type="button" class="ria-scenario" data-scenario="legal">' +
                    '<span class="ria-scenario-emoji" aria-hidden="true">⚖️</span>' +
                    '<span>Бесплатная юр. помощь по ремонту</span>' +
                '</button>' +
                '<button type="button" class="ria-scenario" data-scenario="handoff">' +
                    '<span class="ria-scenario-emoji" aria-hidden="true">👨‍💼</span>' +
                    '<span>Позвать живого админа</span>' +
                '</button>' +
            '</div>';
    }

    function renderMasters(masters) {
        var html = '<div class="ria-masters">';
        for (var i = 0; i < masters.length; i++) {
            var m = masters[i] || {};
            html += '<div class="ria-master">' +
                '<div class="ria-master-name">' + escapeHtml(m.name || 'Мастер') +
                    (m.is_free_this_week ? '<span class="ria-master-free">свободен</span>' : '') +
                '</div>' +
                '<div class="ria-master-meta">' + escapeHtml(m.specialty || '') + '</div>' +
                '<div class="ria-master-meta">📍 ' + escapeHtml((m.districts || []).join(', ') || 'весь регион') +
                    (m.experience ? ' • ' + escapeHtml(m.experience) : '') + '</div>' +
                (m.price_from ? '<div class="ria-master-price">' + escapeHtml(m.price_from) + '</div>' : '') +
            '</div>';
        }
        html += '<div class="ria-master-meta" style="text-align:center;">' +
            '<a href="masters.html" target="_blank" rel="noopener">Открыть каталог проверенных мастеров →</a>' +
            '</div>';
        html += '</div>';
        return html;
    }

    function addLog(item) {
        state.log.push(item);
        if (state.log.length > 40) state.log = state.log.slice(-40);
        renderLog();
        scrollToBottom();
        save();
    }

    function scrollToBottom() {
        if (!els.body) return;
        els.body.scrollTop = els.body.scrollHeight;
    }

    function showTyping() {
        if (!els.body) return;
        var div = document.createElement('div');
        div.className = 'ria-msg ria-msg-bot';
        div.id = 'riaTyping';
        div.innerHTML = '<div class="ria-bubble"><span class="ria-typing"><span></span><span></span><span></span></span></div>';
        els.body.appendChild(div);
        scrollToBottom();
    }

    function hideTyping() {
        var t = document.getElementById('riaTyping');
        if (t && t.parentNode) t.parentNode.removeChild(t);
    }

    /* ---------- Клики по кнопкам внутри чата ---------- */

    function onBodyClick(e) {
        var scenario = e.target.closest ? e.target.closest('[data-scenario]') : null;
        if (scenario) {
            onScenario(scenario.getAttribute('data-scenario'));
            return;
        }
        var tzBtn = e.target.closest ? e.target.closest('[data-tz-send]') : null;
        if (tzBtn) {
            sendTzToMasters();
        }
    }

    function onScenario(kind) {
        if (kind === 'tz') {
            state.mode = 'tz';
            addLog({
                role: 'bot',
                text: '📋 Отлично! Опишите задачу одним сообщением: что нужно сделать, объём и район.\n' +
                      'Например: «Положить плитку в санузле 4 м², ЗЖМ» или «Забор из профлиста 30 метров, Аксай».\n\n' +
                      'Я сформирую техническое задание, покажу вилку цен по Ростову-на-Дону на 2026 год и подберу свободных мастеров.'
            });
            setPlaceholder('Опишите задачу: что сделать, объём, район…');
            if (els.input) els.input.focus();
        } else if (kind === 'legal') {
            state.mode = 'legal';
            addLog({
                role: 'bot',
                text: '⚖️ Бесплатная первичная юридическая консультация по строительству и ремонту.\n' +
                      'Напишите ваш вопрос: договор подряда, предоплата, смета, скрытые дефекты, гарантия, спор с подрядчиком ' +
                      '(ГК РФ гл. 37, ЗоЗПП).'
            });
            setPlaceholder('Ваш юридический вопрос…');
            if (els.input) els.input.focus();
        } else if (kind === 'handoff') {
            openHandoffForm();
        }
        save();
    }

    function setPlaceholder(text) {
        if (els.input) els.input.placeholder = text;
    }

    /* ---------- Отправка сообщения ИИ ---------- */

    function onSendClick() {
        var text = els.input ? els.input.value.trim() : '';
        if (!text || state.busy) return;
        if (els.input) {
            els.input.value = '';
            autoGrow();
        }
        sendMessage(text);
    }

    function sendMessage(text) {
        state.busy = true;
        updateSendState();
        addLog({ role: 'user', text: text });
        showTyping();

        var payload = {
            session_id: state.sessionId,
            mode: state.mode || 'general',
            message: text,
            history: state.history.slice(-10)
        };

        fetch(API_BASE + '/api/ai/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        })
            .then(function (resp) {
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                return resp.json();
            })
            .then(function (data) {
                hideTyping();
                state.busy = false;
                updateSendState();

                var reply = (data && data.reply) ? data.reply : 'Извините, не удалось получить ответ. Попробуйте ещё раз.';
                var masters = (data && data.suggested_masters) || [];
                var tz = null;

                if (data && data.category) state.lastCategory = data.category;
                if (state.mode === 'tz' && data && data.tz) {
                    tz = data.tz;
                    state.lastTz = tz;
                }

                state.history.push({ role: 'user', content: text });
                state.history.push({ role: 'assistant', content: reply });
                if (state.history.length > 20) state.history = state.history.slice(-20);

                addLog({ role: 'bot', text: reply, masters: masters, tz: tz });
            })
            .catch(function (err) {
                hideTyping();
                state.busy = false;
                updateSendState();
                addLog({
                    role: 'bot',
                    text: '⚠️ Не удалось связаться с ИИ-сервером. Попробуйте ещё раз через минуту — ' +
                          'или нажмите «👨‍💼 Позвать живого админа» / оставьте заявку на сайте.'
                });
            });
    }

    function updateSendState() {
        if (els.send) els.send.disabled = !!state.busy;
    }

    /* ---------- «Отправить это ТЗ мастерам» ---------- */

    function sendTzToMasters() {
        var tz = state.lastTz;
        if (!tz) {
            // если ТЗ ещё не сформировано — берём последнее сообщение пользователя
            for (var i = state.log.length - 1; i >= 0; i--) {
                if (state.log[i].role === 'user') { tz = state.log[i].text; break; }
            }
        }
        if (!tz) {
            tz = 'Клиент просит связаться и уточнить задачу (заявка из ИИ-виджета).';
        }
        var preset = {
            description: tz,
            category: state.lastCategory || ''
        };

        // На masters.html форма заявки уже есть — открываем её и подставляем ТЗ
        if (window.RI_LEAD && typeof window.RI_LEAD.open === 'function') {
            window.RI_LEAD.open(preset);
            setOpen(false);
            return;
        }

        // На остальных страницах — сохраняем ТЗ и переходим к форме заявки
        try {
            window.sessionStorage.setItem(TZ_KEY, JSON.stringify(preset));
        } catch (e) {}
        window.location.href = 'masters.html#lead';
    }

    /* ---------- Вызов живого администратора ---------- */

    function openHandoffForm() {
        if (!els.handoffSlot || state.handoffOpen) return;
        state.handoffOpen = true;

        var summary = state.lastTz || '';
        if (!summary) {
            for (var i = state.log.length - 1; i >= 0; i--) {
                if (state.log[i].role === 'user') { summary = state.log[i].text; break; }
            }
        }

        els.handoffSlot.innerHTML = '' +
            '<div class="ria-handoff" id="riaHandoffForm">' +
                '<p class="ria-handoff-title">👨‍💼 Вызвать живого администратора</p>' +
                '<label class="ria-handoff-field">' +
                    '<span class="ria-handoff-label">👤 Ваше имя</span>' +
                    '<input type="text" id="riaHandoffName" placeholder="Как к вам обращаться" autocomplete="name">' +
                '</label>' +
                '<label class="ria-handoff-field">' +
                    '<span class="ria-handoff-label">📞 Телефон *</span>' +
                    '<input type="tel" id="riaHandoffPhone" placeholder="+7 (___) ___-__-__" inputmode="tel" autocomplete="tel">' +
                '</label>' +
                '<label class="ria-handoff-field">' +
                    '<span class="ria-handoff-label">✍️ Кратко о вопросе</span>' +
                    '<textarea id="riaHandoffSummary" rows="2" placeholder="Что случилось / какой вопрос"></textarea>' +
                '</label>' +
                '<div class="ria-handoff-actions">' +
                    '<button type="button" class="ria-btn ria-btn-primary" id="riaHandoffSubmit">Вызвать администратора</button>' +
                    '<button type="button" class="ria-btn ria-btn-ghost" id="riaHandoffCancel">Отмена</button>' +
                '</div>' +
                '<div class="ria-handoff-error" id="riaHandoffError"></div>' +
            '</div>';

        var summaryEl = document.getElementById('riaHandoffSummary');
        if (summaryEl && summary) {
            summaryEl.value = String(summary).slice(0, 500);
        }
        els.handoffBtn.textContent = '✕ Скрыть форму вызова админа';
        scrollToBottom();
    }

    function closeHandoffForm() {
        state.handoffOpen = false;
        if (els.handoffSlot) els.handoffSlot.innerHTML = '';
        if (els.handoffBtn) els.handoffBtn.textContent = '👨‍💼 Позвать живого админа';
    }

    function onHandoffClick(e) {
        if (e.target.id === 'riaHandoffCancel') {
            closeHandoffForm();
            return;
        }
        if (e.target.id === 'riaHandoffSubmit') {
            submitHandoff();
        }
    }

    function showHandoffError(text) {
        var err = document.getElementById('riaHandoffError');
        if (!err) return;
        err.textContent = text;
        err.style.display = 'block';
    }

    function submitHandoff() {
        var nameEl = document.getElementById('riaHandoffName');
        var phoneEl = document.getElementById('riaHandoffPhone');
        var summaryEl = document.getElementById('riaHandoffSummary');
        var btn = document.getElementById('riaHandoffSubmit');

        var name = nameEl ? nameEl.value.trim() : '';
        var phone = phoneEl ? phoneEl.value.trim() : '';
        var summary = summaryEl ? summaryEl.value.trim() : '';

        var digits = phone.replace(/\D/g, '');
        if (digits.length < 10) {
            showHandoffError('Укажите корректный номер телефона — администратор перезвонит.');
            if (phoneEl) phoneEl.focus();
            return;
        }

        if (!summary) {
            summary = 'Клиент просит связаться с администратором (запрос из ИИ-виджета).';
        }

        if (btn) {
            btn.disabled = true;
            btn.textContent = '⏳ Отправляем…';
        }

        fetch(API_BASE + '/api/ai/handoff', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                session_id: state.sessionId,
                client_name: name,
                client_phone: phone,
                summary: summary
            })
        })
            .then(function (resp) {
                return resp.json().then(function (data) {
                    if (!resp.ok) throw new Error((data && data.message) || ('HTTP ' + resp.status));
                    return data;
                });
            })
            .then(function (data) {
                closeHandoffForm();
                addLog({
                    role: 'bot',
                    text: '✅ ' + ((data && data.message) || 'Заявка передана администратору. Он свяжется с вами в ближайшее время.')
                });
            })
            .catch(function (err) {
                if (btn) {
                    btn.disabled = false;
                    btn.textContent = 'Вызвать администратора';
                }
                showHandoffError('Не удалось отправить: ' + (err && err.message ? err.message : 'ошибка сети') +
                    '. Позвоните: 8 (906) 233-46-68 или напишите в MAX.');
            });
    }

    /* ---------- Старт ---------- */

    // Баннер cookie (z-index 9999) лежит внизу экрана — поднимаем виджет над ним
    function liftAboveCookieBanner() {
        if (!els.root) return;
        var banner = document.getElementById('cookieConsent');
        var visible = banner && !banner.hasAttribute('hidden') &&
            banner.style.display !== 'none' && banner.offsetHeight > 0;
        if (visible) {
            els.root.style.setProperty('--ria-lift', (banner.offsetHeight + 14) + 'px');
            els.root.classList.add('ria-lifted');
        } else {
            els.root.classList.remove('ria-lifted');
        }
    }

    function watchCookieBanner() {
        liftAboveCookieBanner();
        var banner = document.getElementById('cookieConsent');
        if (banner && window.MutationObserver) {
            var mo = new MutationObserver(liftAboveCookieBanner);
            mo.observe(banner, { attributes: true, attributeFilter: ['hidden', 'style'] });
        }
        var accept = document.getElementById('cookieAccept');
        if (accept) accept.addEventListener('click', function () {
            setTimeout(liftAboveCookieBanner, 50);
        });
        window.addEventListener('resize', liftAboveCookieBanner);
    }

    // Модалка заявки на masters.html (z-index 10000): пока она открыта, виджет не показываем
    function watchLeadModal() {
        var modal = document.getElementById('riLeadModal');
        if (!modal || !els.root) return;
        function sync() {
            var open = !modal.hasAttribute('hidden');
            els.root.classList.toggle('ria-hidden', open);
        }
        if (window.MutationObserver) {
            var mo = new MutationObserver(sync);
            mo.observe(modal, { attributes: true, attributeFilter: ['hidden'] });
        }
        sync();
    }

    function init() {
        restore();
        build();
        updateSendState();
        watchCookieBanner();
        watchLeadModal();
        if (state.log.length) {
            renderLog();
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
