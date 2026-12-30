/* ============================================================
   cabinet.js — Личный кабинет мастера «Рядом Исполнители»
   Вход по 4-значному коду из MAX, анкета регистрации с сайта,
   управление профилем, статусом, прайсом, медиа и заказами.
   ============================================================ */
(function () {
    'use strict';

    var TOKEN_KEY = 'ri_cabinet_token';
    var token = null;
    var master = null;
    var leads = [];
    var pendingPhotos = [];   // File[]
    var pendingVideo = null;  // File | null
    var previewUrls = [];

    function $(id) { return document.getElementById(id); }

    function apiBase() {
        return (window.RI_CONFIG && window.RI_CONFIG.API_BASE_URL) || '';
    }

    function apiFetch(path, opts) {
        opts = opts || {};
        var headers = opts.headers || {};
        if (token) headers['Authorization'] = 'Bearer ' + token;
        opts.headers = headers;
        return fetch(apiBase() + path, opts).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (data) {
                if (!response.ok) {
                    var err = new Error((data && data.message) || ('HTTP ' + response.status));
                    err.data = data;
                    throw err;
                }
                return data;
            });
        });
    }

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function applyPhoneMask(raw) {
        var digits = String(raw).replace(/\D/g, '');
        if (!digits) return '';
        if (digits.charAt(0) === '8' || digits.charAt(0) === '9') {
            if (digits.charAt(0) === '8') digits = '7' + digits.slice(1);
            else digits = '7' + digits;
        }
        digits = digits.slice(0, 11);
        var out = '+7';
        if (digits.length > 1) out += ' (' + digits.slice(1, 4);
        if (digits.length >= 5) out += ') ' + digits.slice(4, 7);
        if (digits.length >= 8) out += '-' + digits.slice(7, 9);
        if (digits.length >= 10) out += '-' + digits.slice(9, 11);
        return out;
    }

    function phoneDigitsCount(value) {
        return String(value).replace(/\D/g, '').length;
    }

    function showMsg(el, text, kind) {
        if (!el) return;
        el.textContent = text;
        el.className = 'rc-msg ' + (kind || 'ok');
        el.hidden = false;
    }

    function hideMsg(el) {
        if (el) el.hidden = true;
    }

    function mediaUrl(u) {
        if (!u) return null;
        u = String(u);
        if (u.indexOf('http://') === 0 || u.indexOf('https://') === 0) return u;
        if (u.indexOf('/uploads/') === 0) return apiBase() + u;
        return null;
    }

    document.addEventListener('DOMContentLoaded', init);

    function init() {
        initBurger();
        initTabs();
        initLogin();
        initRegister();
        initCabinet();

        try { token = window.localStorage.getItem(TOKEN_KEY); } catch (e) { token = null; }
        if (token) {
            loadMe().catch(function () {
                // токен устарел — возвращаемся к экрану входа
                token = null;
                try { window.localStorage.removeItem(TOKEN_KEY); } catch (e) {}
                showAuth();
            });
        } else {
            showAuth();
        }
    }

    /* ---------- Бургер-меню ---------- */
    function initBurger() {
        var burger = document.querySelector('.burger-toggle');
        var nav = $('siteNav');
        if (!burger || !nav) return;
        burger.addEventListener('click', function () {
            var open = nav.classList.toggle('open');
            burger.setAttribute('aria-expanded', open ? 'true' : 'false');
        });
        document.addEventListener('click', function (event) {
            if (!nav.classList.contains('open')) return;
            if (nav.contains(event.target) || burger.contains(event.target)) return;
            nav.classList.remove('open');
            burger.setAttribute('aria-expanded', 'false');
        });
        window.addEventListener('resize', function () {
            if (window.innerWidth > 768 && nav.classList.contains('open')) {
                nav.classList.remove('open');
                burger.setAttribute('aria-expanded', 'false');
            }
        });
    }

    /* ---------- Вкладки экрана входа ---------- */
    function initTabs() {
        var tabs = document.querySelectorAll('.rc-tab');
        for (var i = 0; i < tabs.length; i++) {
            tabs[i].addEventListener('click', function () {
                var target = this.getAttribute('data-tab');
                for (var j = 0; j < tabs.length; j++) {
                    var active = tabs[j] === this;
                    tabs[j].classList.toggle('active', active);
                    tabs[j].setAttribute('aria-selected', active ? 'true' : 'false');
                }
                $('paneLogin').hidden = target !== 'login';
                $('paneRegister').hidden = target !== 'register';
            });
        }
    }

    function showAuth() {
        $('cabAuth').hidden = false;
        $('cabApp').hidden = true;
    }

    function showApp() {
        $('cabAuth').hidden = true;
        $('cabApp').hidden = false;
    }

    /* ---------- Вход по коду ---------- */
    function initLogin() {
        var phoneInput = $('loginPhone');
        var codeInput = $('loginCode');
        var loginForm = $('loginForm');
        var codeForm = $('codeForm');
        var hint = $('loginHint');
        var msg = $('loginMsg');

        if (phoneInput) {
            phoneInput.addEventListener('input', function () {
                phoneInput.value = applyPhoneMask(phoneInput.value);
            });
        }

        if (loginForm) {
            loginForm.addEventListener('submit', function (e) {
                e.preventDefault();
                hideMsg(msg);
                var phone = phoneInput.value;
                if (phoneDigitsCount(phone) < 10) {
                    showMsg(msg, 'Укажите корректный номер телефона.', 'err');
                    phoneInput.focus();
                    return;
                }
                var btn = $('loginRequestBtn');
                btn.disabled = true;
                btn.textContent = '⏳ Отправляем код...';
                apiFetch('/api/cabinet/request-code', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ phone: phone })
                }).then(function (data) {
                    btn.disabled = false;
                    btn.textContent = 'Получить код в MAX';
                    hint.hidden = false;
                    if (data.sent_to_max) {
                        hint.textContent = '✅ Код отправлен в личный чат MAX. Введите его ниже. ' + (data.hint || '');
                    } else {
                        hint.textContent = '⚠️ Код сформирован, но не отправлен автоматически. ' + (data.hint || '');
                    }
                    codeForm.hidden = false;
                    loginForm.hidden = true;
                    codeInput.focus();
                }).catch(function (err) {
                    btn.disabled = false;
                    btn.textContent = 'Получить код в MAX';
                    showMsg(msg, err.message || 'Не удалось запросить код. Попробуйте позже.', 'err');
                });
            });
        }

        var changeBtn = $('loginChangePhone');
        if (changeBtn) {
            changeBtn.addEventListener('click', function () {
                codeForm.hidden = true;
                loginForm.hidden = false;
                hint.hidden = true;
                hideMsg(msg);
                codeInput.value = '';
                phoneInput.focus();
            });
        }

        if (codeForm) {
            codeForm.addEventListener('submit', function (e) {
                e.preventDefault();
                hideMsg(msg);
                var code = String(codeInput.value || '').replace(/\D/g, '');
                if (code.length !== 4) {
                    showMsg(msg, 'Введите 4-значный код из MAX.', 'err');
                    codeInput.focus();
                    return;
                }
                var btn = $('loginVerifyBtn');
                btn.disabled = true;
                btn.textContent = '⏳ Проверяем...';
                apiFetch('/api/cabinet/verify-code', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ phone: phoneInput.value, code: code })
                }).then(function (data) {
                    btn.disabled = false;
                    btn.textContent = 'Войти в кабинет';
                    if (!data.ok || !data.token) throw new Error(data.message || 'Не удалось войти.');
                    token = data.token;
                    try { window.localStorage.setItem(TOKEN_KEY, token); } catch (err) {}
                    return loadMe();
                }).catch(function (err) {
                    btn.disabled = false;
                    btn.textContent = 'Войти в кабинет';
                    showMsg(msg, err.message || 'Неверный код.', 'err');
                });
            });
        }
    }

    /* ---------- Регистрация с сайта ---------- */
    function initRegister() {
        var form = $('registerForm');
        if (!form) return;
        var phone = $('regPhone');
        var consent1 = $('regConsentPolicy');
        var consent2 = $('regConsentPublish');
        var submit = $('regSubmitBtn');
        var msg = $('regMsg');

        if (phone) {
            phone.addEventListener('input', function () {
                phone.value = applyPhoneMask(phone.value);
            });
        }

        function updateBtn() {
            if (submit) submit.disabled = !(consent1 && consent1.checked && consent2 && consent2.checked);
        }
        if (consent1) consent1.addEventListener('change', updateBtn);
        if (consent2) consent2.addEventListener('change', updateBtn);
        updateBtn();

        form.addEventListener('submit', function (e) {
            e.preventDefault();
            hideMsg(msg);
            var name = $('regName').value.trim();
            var phoneVal = phone.value;
            var category = $('regCategory').value;
            var specialty = $('regSpecialty').value.trim();
            if (name.length < 2) { showMsg(msg, 'Укажите имя или название бригады.', 'err'); $('regName').focus(); return; }
            if (phoneDigitsCount(phoneVal) < 10) { showMsg(msg, 'Укажите корректный телефон.', 'err'); phone.focus(); return; }
            if (!category) { showMsg(msg, 'Выберите категорию работ.', 'err'); $('regCategory').focus(); return; }
            if (specialty.length < 3) { showMsg(msg, 'Опишите специализацию одной строкой.', 'err'); $('regSpecialty').focus(); return; }
            if (!(consent1.checked && consent2.checked)) {
                showMsg(msg, 'Необходимо согласие на обработку ПДн (152-ФЗ) и публикацию данных.', 'err');
                return;
            }

            submit.disabled = true;
            submit.textContent = '⏳ Отправляем анкету...';
            apiFetch('/api/masters/register', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    name: name,
                    phone: phoneVal,
                    city: $('regCity').value,
                    category: category,
                    specialty: specialty,
                    price_list: $('regPriceList').value.trim(),
                    about: $('regAbout').value.trim(),
                    consent_152fz: true
                })
            }).then(function (data) {
                submit.textContent = '📨 Отправить анкету на проверку';
                showMsg(msg, '✅ ' + (data.message || 'Анкета отправлена на проверку администратору.'), 'ok');
                form.reset();
                updateBtn();
            }).catch(function (err) {
                submit.disabled = false;
                submit.textContent = '📨 Отправить анкету на проверку';
                showMsg(msg, err.message || 'Не удалось отправить анкету. Попробуйте позже.', 'err');
            });
        });
    }

    /* ---------- Кабинет ---------- */
    function initCabinet() {
        var logout = $('cabLogout');
        if (logout) {
            logout.addEventListener('click', function () {
                token = null;
                master = null;
                try { window.localStorage.removeItem(TOKEN_KEY); } catch (e) {}
                showAuth();
            });
        }

        var avail = $('cabAvailable');
        if (avail) {
            avail.addEventListener('change', function () {
                setAvailability(avail.checked);
            });
        }

        var profileForm = $('profileForm');
        if (profileForm) {
            profileForm.addEventListener('submit', function (e) {
                e.preventDefault();
                saveProfile();
            });
        }

        var priceAdd = $('priceAddRow');
        if (priceAdd) priceAdd.addEventListener('click', function () { addPriceRow('', ''); });

        var priceSave = $('priceSaveBtn');
        if (priceSave) priceSave.addEventListener('click', savePriceList);

        initMedia();
    }

    function loadMe() {
        return apiFetch('/api/cabinet/me', { method: 'GET' }).then(function (data) {
            if (!data.ok) throw new Error(data.message || 'Ошибка входа.');
            master = data.master;
            leads = data.leads || [];
            renderCabinet();
            showApp();
        });
    }

    function renderCabinet() {
        if (!master) return;
        $('cabName').textContent = master.name || 'Мастер';
        $('cabSub').textContent = (master.specialty || 'Исполнитель') +
            (master.city ? ' • ' + master.city : '') +
            (master.status && master.status !== 'approved' ? ' • статус: на проверке' : '');

        var avail = $('cabAvailable');
        if (avail) avail.checked = !!master.is_available;
        renderStatusText(!!master.is_available);

        $('profName').value = master.name || '';
        $('profCity').value = master.city || '';
        $('profSpecialty').value = master.specialty || '';
        $('profAbout').value = master.about || master.description || '';

        renderPriceRows();
        renderGallery();
    }

    function renderStatusText(isFree) {
        var el = $('cabStatusText');
        if (!el) return;
        if (isFree) {
            el.textContent = '🟢 Свободен на этой неделе';
            el.className = 'rc-status-text free';
        } else {
            el.textContent = '🔴 Временно занят';
            el.className = 'rc-status-text busy';
        }
    }

    function setAvailability(isFree) {
        apiFetch('/api/cabinet/me', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ is_available: !!isFree })
        }).then(function (data) {
            if (data && data.master) {
                master = data.master;
                renderStatusText(!!master.is_available);
            }
        }).catch(function (err) {
            // Откатываем переключатель при ошибке
            var avail = $('cabAvailable');
            if (avail) avail.checked = !isFree;
            alert('Не удалось обновить статус: ' + (err.message || 'ошибка сети'));
        });
    }

    function saveProfile() {
        var btn = $('profSaveBtn');
        btn.disabled = true;
        btn.textContent = '⏳ Сохраняем...';
        apiFetch('/api/cabinet/me', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                name: $('profName').value.trim(),
                city: $('profCity').value.trim(),
                specialty: $('profSpecialty').value.trim(),
                about: $('profAbout').value.trim()
            })
        }).then(function (data) {
            btn.disabled = false;
            btn.textContent = '💾 Сохранить профиль';
            if (data && data.master) {
                master = data.master;
                renderCabinet();
            }
            alert('Профиль сохранён.');
        }).catch(function (err) {
            btn.disabled = false;
            btn.textContent = '💾 Сохранить профиль';
            alert('Не удалось сохранить профиль: ' + (err.message || 'ошибка сети'));
        });
    }

    /* ---------- Мини-прайс ---------- */
    function parsePriceLines(priceList) {
        var rows = [];
        var lines = String(priceList || '').split('\n')
            .map(function (l) { return l.trim(); })
            .filter(function (l) { return l.length > 0; });
        // Первая строка price_list — специализация (дублирует поле профиля), пропускаем её
        lines.slice(1).forEach(function (line) {
            var parts = line.split(/\s+[—–-]\s+/);
            if (parts.length >= 2) {
                rows.push({ service: parts[0].trim(), price: parts.slice(1).join(' — ').trim() });
            } else {
                rows.push({ service: line, price: '' });
            }
        });
        return rows;
    }

    function renderPriceRows() {
        var wrap = $('priceRows');
        if (!wrap) return;
        wrap.innerHTML = '';
        var rows = parsePriceLines(master && master.price_list);
        if (!rows.length) rows = [{ service: '', price: '' }];
        rows.forEach(function (row) { addPriceRow(row.service, row.price); });
    }

    function addPriceRow(service, price) {
        var wrap = $('priceRows');
        if (!wrap) return;
        var row = document.createElement('div');
        row.className = 'rc-price-row';
        row.innerHTML =
            '<input type="text" class="rc-price-service" placeholder="Услуга (например: Укладка плитки)" value="' + escapeHtml(service) + '">' +
            '<input type="text" class="rc-price-price" placeholder="от 1 800 ₽/м²" value="' + escapeHtml(price) + '">' +
            '<button type="button" class="rc-price-del" aria-label="Удалить строку">✕</button>';
        row.querySelector('.rc-price-del').addEventListener('click', function () {
            row.parentNode.removeChild(row);
        });
        wrap.appendChild(row);
    }

    function savePriceList() {
        var rows = document.querySelectorAll('#priceRows .rc-price-row');
        var lines = [];
        var specialty = ($('profSpecialty').value || '').trim() || (master && master.specialty) || '';
        // Первая строка — специализация (её пропускает рендер карточки на masters.html)
        lines.push(specialty);
        for (var i = 0; i < rows.length; i++) {
            var service = rows[i].querySelector('.rc-price-service').value.trim();
            var price = rows[i].querySelector('.rc-price-price').value.trim();
            if (!service && !price) continue;
            lines.push(price ? (service + ' — ' + price) : service);
        }
        var btn = $('priceSaveBtn');
        btn.disabled = true;
        btn.textContent = '⏳ Сохраняем...';
        apiFetch('/api/cabinet/me', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ price_list: lines.join('\n') })
        }).then(function (data) {
            btn.disabled = false;
            btn.textContent = '💾 Сохранить прайс';
            if (data && data.master) master = data.master;
            alert('Прайс сохранён.');
        }).catch(function (err) {
            btn.disabled = false;
            btn.textContent = '💾 Сохранить прайс';
            alert('Не удалось сохранить прайс: ' + (err.message || 'ошибка сети'));
        });
    }

    /* ---------- Медиа ---------- */
    function initMedia() {
        var photosInput = $('mediaPhotos');
        var videoInput = $('mediaVideo');
        var uploadBtn = $('mediaUploadBtn');

        if (photosInput) {
            photosInput.addEventListener('change', function () {
                var files = Array.prototype.slice.call(photosInput.files || []);
                files.forEach(function (f) { pendingPhotos.push(f); });
                photosInput.value = '';
                renderPending();
            });
        }
        if (videoInput) {
            videoInput.addEventListener('change', function () {
                if (videoInput.files && videoInput.files[0]) {
                    pendingVideo = videoInput.files[0];
                }
                videoInput.value = '';
                renderPending();
            });
        }
        if (uploadBtn) uploadBtn.addEventListener('click', uploadMedia);
    }

    function renderPending() {
        var wrap = $('pendingPreviews');
        var uploadBtn = $('mediaUploadBtn');
        if (!wrap) return;
        // Освобождаем старые object URL
        previewUrls.forEach(function (u) { try { URL.revokeObjectURL(u); } catch (e) {} });
        previewUrls = [];
        wrap.innerHTML = '';

        pendingPhotos.forEach(function (file, index) {
            var url = URL.createObjectURL(file);
            previewUrls.push(url);
            var item = document.createElement('div');
            item.className = 'rc-pending-item';
            item.innerHTML = '<img src="' + url + '" alt="Фото"><button type="button" class="rc-pending-remove" aria-label="Убрать">✕</button>';
            item.querySelector('button').addEventListener('click', function () {
                pendingPhotos.splice(index, 1);
                renderPending();
            });
            wrap.appendChild(item);
        });

        if (pendingVideo) {
            var vurl = URL.createObjectURL(pendingVideo);
            previewUrls.push(vurl);
            var vitem = document.createElement('div');
            vitem.className = 'rc-pending-item';
            vitem.innerHTML = '<video src="' + vurl + '" muted playsinline></video><button type="button" class="rc-pending-remove" aria-label="Убрать">✕</button>';
            vitem.querySelector('button').addEventListener('click', function () {
                pendingVideo = null;
                renderPending();
            });
            wrap.appendChild(vitem);
        }

        if (uploadBtn) uploadBtn.disabled = !(pendingPhotos.length || pendingVideo);
    }

    function uploadMedia() {
        if (!pendingPhotos.length && !pendingVideo) return;
        var btn = $('mediaUploadBtn');
        var msg = $('mediaMsg');
        hideMsg(msg);
        btn.disabled = true;
        btn.textContent = '⏳ Загружаем...';

        var fd = new FormData();
        pendingPhotos.forEach(function (file, i) {
            fd.append('photos', file, file.name || ('photo-' + (i + 1) + '.jpg'));
        });
        if (pendingVideo) {
            fd.append('video', pendingVideo, pendingVideo.name || 'video.mp4');
        }

        apiFetch('/api/cabinet/upload-media', { method: 'POST', body: fd })
            .then(function (data) {
                btn.textContent = '⬆️ Загрузить выбранные файлы';
                if (data && data.master) {
                    master = data.master;
                    renderGallery();
                }
                pendingPhotos = [];
                pendingVideo = null;
                renderPending();
                showMsg(msg, '✅ Файлы загружены и добавлены в вашу карточку.', 'ok');
            })
            .catch(function (err) {
                btn.disabled = false;
                btn.textContent = '⬆️ Загрузить выбранные файлы';
                showMsg(msg, 'Не удалось загрузить файлы: ' + (err.message || 'ошибка сети'), 'err');
            });
    }

    function renderGallery() {
        var wrap = $('cabGallery');
        if (!wrap || !master) return;
        var html = '';
        var photos = (master.portfolio_photos || []).map(mediaUrl).filter(Boolean);
        photos.forEach(function (url) {
            html += '<div class="rc-gallery-item"><img src="' + escapeHtml(url) + '" alt="Фото работы" loading="lazy">' +
                '<span class="rc-gallery-tag">Фото</span></div>';
        });
        var vurl = mediaUrl(master.video_url);
        if (vurl) {
            html += '<div class="rc-gallery-item"><video src="' + escapeHtml(vurl) + '" muted playsinline controls preload="metadata"></video>' +
                '<span class="rc-gallery-tag">Видео</span></div>';
        }
        wrap.innerHTML = html;
    }

    /* ---------- Мои заказы ---------- */
    function renderLeads() {
        var wrap = $('cabLeads');
        if (!wrap) return;
        if (!leads || !leads.length) {
            wrap.innerHTML = '';
            return;
        }
        wrap.innerHTML = leads.map(function (lead) {
            var status = lead.status === 'in_progress' ? 'В работе' : (lead.status || '—');
            var date = String(lead.created_at || '').replace('T', ' ').slice(0, 16);
            return '<div class="rc-lead">' +
                '<div class="rc-lead-head">' +
                    '<span>Заявка №' + escapeHtml(lead.id) + ' • ' + escapeHtml(lead.city || 'Ростов-на-Дону') + '</span>' +
                    '<span class="rc-lead-status">' + escapeHtml(status) + '</span>' +
                '</div>' +
                '<div class="rc-lead-title">' + escapeHtml(lead.category || 'Заявка') +
                    (lead.district ? ' • ' + escapeHtml(lead.district) : '') + '</div>' +
                (lead.description ? '<p class="rc-lead-desc">' + escapeHtml(lead.description) + '</p>' : '') +
                '<div class="rc-lead-contacts">' +
                    '👤 ' + escapeHtml(lead.client_name || 'Клиент') + ' • ' +
                    (lead.client_phone
                        ? '<a href="tel:' + escapeHtml(String(lead.client_phone).replace(/[^+\d]/g, '')) + '">' + escapeHtml(lead.client_phone) + '</a>'
                        : '—') +
                '</div>' +
                (date ? '<div class="rc-lead-head" style="margin-top:8px;margin-bottom:0;">📅 ' + escapeHtml(date) + '</div>' : '') +
            '</div>';
        }).join('');
    }

    // Вызываем рендер заказов после отрисовки кабинета
    var _renderCabinet = renderCabinet;
    renderCabinet = function () {
        _renderCabinet();
        renderLeads();
    };
})();
