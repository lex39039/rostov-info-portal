/* ============================================================
   masters.js — логика раздела «Рядом Исполнители»
   Загрузка masters.json, автопроверка тарифов, умная сортировка,
   мгновенная клиентская фильтрация, заявка с фото и голосом.
   Все функции изолированы (IIFE).
   ============================================================ */
(function () {
    'use strict';

    var CATEGORY_LABELS = {
        stroitelstvo: 'Строительство домов под ключ',
        fundament: 'Фундамент и бетонные работы',
        krovlya: 'Кровля и фасады',
        remont: 'Ремонт квартир и внутренняя отделка',
        plitka: 'Плиточные работы и полы',
        santehnika: 'Сантехника и отопление',
        elektrika: 'Электрика и слаботочка',
        okna: 'Окна, двери и балконы',
        dvor: 'Двор, заборы и благоустройство'
    };

    var state = {
        district: 'all',
        category: 'all',
        freeOnly: false,
        emergencyOnly: false
    };

    var masters = [];
    var els = {};

    /* Состояние формы заявки */
    var lead = {
        photoFiles: [],   // сжатые Blob
        voiceBlob: null,
        voiceUrl: null,
        recorder: null,
        chunks: [],
        timerId: null,
        seconds: 0,
        submitting: false
    };

    document.addEventListener('DOMContentLoaded', init);

    function init() {
        els.grid = document.getElementById('riGrid');
        els.counter = document.getElementById('riCounter');
        els.freeToggle = document.getElementById('riFreeToggle');
        els.emergencyToggle = document.getElementById('riEmergencyToggle');

        bindPills('riDistricts', 'district');
        bindPills('riCategories', 'category');

        if (els.freeToggle) {
            els.freeToggle.addEventListener('change', function () {
                state.freeOnly = els.freeToggle.checked;
                render();
            });
        }
        if (els.emergencyToggle) {
            els.emergencyToggle.addEventListener('change', function () {
                state.emergencyOnly = els.emergencyToggle.checked;
                render();
            });
        }

        initLeadModal();

        // ТЗ, сгенерированное ИИ-виджетом (ri-assistant.js) на другой странице портала:
        // открываем форму заявки и подставляем текст ТЗ в описание
        try {
            var pendingTz = window.sessionStorage ? window.sessionStorage.getItem('ri_assistant_tz') : null;
            if (pendingTz) {
                window.sessionStorage.removeItem('ri_assistant_tz');
                var preset = JSON.parse(pendingTz);
                if (preset && preset.description && window.RI_LEAD) {
                    window.RI_LEAD.open(preset);
                }
            } else if (window.location.hash === '#lead') {
                openLeadModal(null);
            }
        } catch (err) {}

        load();
    }

    function bindPills(containerId, stateKey) {
        var container = document.getElementById(containerId);
        if (!container) return;
        container.addEventListener('click', function (e) {
            var pill = e.target.closest('.ri-pill');
            if (!pill) return;
            state[stateKey] = pill.getAttribute('data-value');
            var pills = container.querySelectorAll('.ri-pill');
            for (var i = 0; i < pills.length; i++) {
                pills[i].classList.toggle('active', pills[i] === pill);
            }
            render();
        });
    }

    /* ---------- Загрузка данных: API с откатом на локальный JSON ---------- */
    function getApiBaseUrl() {
        return (window.RI_CONFIG && window.RI_CONFIG.API_BASE_URL) || '';
    }

    function loadFromApi() {
        var baseUrl = getApiBaseUrl();
        if (!baseUrl) return Promise.reject(new Error('API_BASE_URL не задан'));
        // Таймаут 4 с: если API зависает (например, домен недоступен),
        // быстро падаем в catch и откатываемся на локальный masters.json
        var controller = (typeof AbortController !== 'undefined') ? new AbortController() : null;
        var timer = controller ? setTimeout(function () { controller.abort(); }, 4000) : null;
        var opts = { method: 'GET' };
        if (controller) opts.signal = controller.signal;
        return fetch(baseUrl + '/api/masters', opts)
            .then(function (response) {
                if (timer) clearTimeout(timer);
                if (!response.ok) throw new Error('HTTP ' + response.status);
                return response.json();
            })
            .then(function (data) {
                if (!data || !Array.isArray(data.masters)) throw new Error('Неверный формат ответа API');
                return data.masters;
            }, function (err) {
                if (timer) clearTimeout(timer);
                throw err;
            });
    }

    function loadFromLocal() {
        return fetch('./masters.json?v=' + Date.now())
            .then(function (response) {
                if (!response.ok) throw new Error('HTTP ' + response.status);
                return response.json();
            });
    }

    function load() {
        loadFromApi()
            .catch(function (apiError) {
                // Безопасный откат на локальный JSON, если API временно недоступен
                console.warn('[ri] API недоступен, использую локальный masters.json:', apiError);
                return loadFromLocal();
            })
            .then(function (data) {
                masters = (Array.isArray(data) ? data : []).map(prepareMaster);
                render();
            })
            .catch(function (error) {
                console.error('[ri] Ошибка загрузки списка мастеров:', error);
                if (els.grid) {
                    els.grid.innerHTML = '<div class="ri-empty">Не удалось загрузить список мастеров. ' +
                        'Попробуйте обновить страницу позже.</div>';
                }
                if (els.counter) els.counter.textContent = '';
            });
    }

    /* ---------- Автопроверка тарифов ---------- */
    function prepareMaster(master) {
        var copy = Object.assign({}, master);
        var today = new Date();
        today.setHours(0, 0, 0, 0);
        var paidUntil = new Date(master.paid_until);
        // Просроченный pro/top автоматически понижается до basic
        if ((master.tariff === 'pro' || master.tariff === 'top') && paidUntil < today) {
            copy.effectiveTariff = 'basic';
            copy.tariffExpired = true;
        } else {
            copy.effectiveTariff = master.tariff;
            copy.tariffExpired = false;
        }
        return copy;
    }

    /* ---------- Перемешивание (Фшер-Йетс) ---------- */
    function shuffle(array) {
        var arr = array.slice();
        for (var i = arr.length - 1; i > 0; i--) {
            var j = Math.floor(Math.random() * (i + 1));
            var tmp = arr[i];
            arr[i] = arr[j];
            arr[j] = tmp;
        }
        return arr;
    }

    /* ---------- Умная сортировка: pro → top → basic, внутри случайный порядок ---------- */
    function sortMasters(list) {
        var groups = { pro: [], top: [], basic: [] };
        list.forEach(function (m) {
            (groups[m.effectiveTariff] || groups.basic).push(m);
        });
        return shuffle(groups.pro).concat(shuffle(groups.top), shuffle(groups.basic));
    }

    /* ---------- Фильтрация ---------- */
    function isMasterAvailable(m) {
        if (m.is_available === undefined || m.is_available === null) return !!m.is_free_this_week;
        return !!m.is_available;
    }

    function getFiltered() {
        return masters.filter(function (m) {
            if (state.district !== 'all' && (m.districts || []).indexOf(state.district) === -1) {
                return false;
            }
            if (state.category !== 'all' && m.category !== state.category) {
                return false;
            }
            if (state.freeOnly && !isMasterAvailable(m)) return false;
            if (state.emergencyOnly && !m.is_emergency_24_7) return false;
            return true;
        });
    }

    /* URL медиа: абсолютные ссылки или загруженные в кабинет /uploads/... */
    function mediaUrl(u) {
        if (!u) return null;
        u = String(u);
        if (u.indexOf('http://') === 0 || u.indexOf('https://') === 0) return u;
        if (u.indexOf('/uploads/') === 0) return getApiBaseUrl() + u;
        return null;
    }

    function renderGallery(master) {
        var photos = (master.portfolio_photos || []).map(mediaUrl).filter(Boolean);
        var videoUrl = mediaUrl(master.video_url);
        if (!photos.length && !videoUrl) return '';
        var html = '<div class="ri-card-gallery">';
        photos.forEach(function (url) {
            html += '<a class="ri-gallery-item" href="' + escapeHtml(url) + '" target="_blank" rel="noopener">' +
                '<img src="' + escapeHtml(url) + '" alt="Фото работы мастера ' + escapeHtml(master.name) + '" loading="lazy"></a>';
        });
        if (videoUrl) {
            html += '<div class="ri-gallery-item">' +
                '<video src="' + escapeHtml(videoUrl) + '" muted playsinline controls preload="metadata"></video>' +
                '</div>';
        }
        html += '</div>';
        return html;
    }

    /* ---------- Рендер ---------- */
    function render() {
        if (!els.grid) return;
        var filtered = sortMasters(getFiltered());

        if (els.counter) {
            els.counter.innerHTML = 'Найдено: <strong>' + filtered.length + '</strong> из ' + masters.length + ' мастеров';
        }

        if (!filtered.length) {
            els.grid.innerHTML = '<div class="ri-empty">По выбранным фильтрам мастеров не найдено. ' +
                'Попробуйте выбрать другой район или категорию.</div>';
            return;
        }

        var html = filtered.map(renderCard).join('');
        els.grid.innerHTML = html;
    }

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function getInitials(name) {
        var words = String(name || '').trim().split(/\s+/).filter(function (w) {
            return /^[А-Яа-яЁёA-Za-z]/.test(w);
        });
        if (!words.length) return '?';
        if (words.length === 1) return words[0].charAt(0).toUpperCase();
        return (words[0].charAt(0) + words[1].charAt(0)).toUpperCase();
    }

    function renderAvatar(master) {
        if (master.avatar) {
            return '<div class="ri-avatar"><img src="' + escapeHtml(master.avatar) +
                '" alt="' + escapeHtml(master.name) + '" loading="lazy" ' +
                'onerror="this.parentNode.textContent=\'' + escapeHtml(getInitials(master.name)) + '\';"></div>';
        }
        // CSS/SVG-заглушка с инициалами, если фото нет
        return '<div class="ri-avatar" aria-hidden="true">' + escapeHtml(getInitials(master.name)) + '</div>';
    }

    function renderCard(master) {
        var tariffClass = master.effectiveTariff === 'pro' ? 'tariff-pro'
            : master.effectiveTariff === 'top' ? 'tariff-top' : '';

        var badge = '';
        if (master.effectiveTariff === 'pro') {
            badge = '<div class="ri-card-badge badge-pro">PRO • Рекомендуем</div>';
        } else if (master.effectiveTariff === 'top') {
            badge = '<div class="ri-card-badge badge-top">ТОП в рубрике</div>';
        }

        var status = '';
        if (isMasterAvailable(master)) {
            status += '<span class="ri-status-free">🟢 Свободен на этой неделе</span>';
        } else {
            status += '<span class="ri-status-busy">🔴 Занят до следующей недели</span>';
        }
        if (master.is_emergency_24_7) {
            status += '<span class="ri-status-emergency">⚡ Аварийка 24/7</span>';
        }

        var districts = (master.districts || []).map(function (d) {
            return '<span class="ri-meta-chip">📍 ' + escapeHtml(d) + '</span>';
        }).join('');

        var trust = (master.trust_badges || []).map(function (b) {
            return '<span class="ri-trust-badge">' + escapeHtml(b) + '</span>';
        }).join('');

        var categoryLabel = CATEGORY_LABELS[master.category] || master.category;

        // Блок «Прайс-лист и работы» (если у мастера заполнен price_list)
        var priceBlock = '';
        if (master.price_list) {
            var priceLines = String(master.price_list).split('\n')
                .map(function (l) { return l.trim(); })
                .filter(function (l) { return l.length > 0; })
                // первая строка — специализация, в прайс не дублируем
                .slice(1);
            if (priceLines.length > 0) {
                priceBlock =
                    '<div class="ri-card-price">' +
                        '<div class="ri-card-price-title">💰 Прайс-лист и работы</div>' +
                        '<ul class="ri-card-price-list">' +
                        priceLines.map(function (l) {
                            return '<li>' + escapeHtml(l) + '</li>';
                        }).join('') +
                        '</ul>' +
                    '</div>';
            }
        }

        return '' +
            '<article class="ri-card ' + tariffClass + '" data-id="' + escapeHtml(master.id) + '">' +
                badge +
                '<div class="ri-card-head">' +
                    renderAvatar(master) +
                    '<div class="ri-card-title">' +
                        '<h3 class="ri-card-name">' + escapeHtml(master.name) + '</h3>' +
                        '<span class="ri-card-verified">✓ ' + escapeHtml(master.verified_status) + '</span>' +
                    '</div>' +
                '</div>' +
                '<p class="ri-card-specialty"><strong>' + escapeHtml(categoryLabel) + '.</strong> ' +
                    escapeHtml(master.specialty) + '</p>' +
                (status ? '<div class="ri-card-status">' + status + '</div>' : '') +
                '<div class="ri-card-meta">' +
                    '<span class="ri-meta-chip ri-price">' + escapeHtml(master.price_from) + '</span>' +
                    '<span class="ri-meta-chip">' + escapeHtml(master.experience) + '</span>' +
                    districts +
                '</div>' +
                '<p class="ri-card-desc">' + escapeHtml(master.description) + '</p>' +
                renderGallery(master) +
                priceBlock +
                (trust ? '<div class="ri-trust">' + trust + '</div>' : '') +
                '<div class="ri-card-actions">' +
                    '<a class="ri-btn ri-btn-call" href="tel:' + escapeHtml(String(master.phone).replace(/[^+\d]/g, '')) + '">📞 Позвонить</a>' +
                    '<a class="ri-btn ri-btn-tg" href="https://t.me/' + escapeHtml(master.telegram) + '" target="_blank" rel="noopener">✈️ Telegram</a>' +
                    '<button type="button" class="ri-btn ri-btn-request" data-request="' + escapeHtml(master.name) + '" data-request-id="' + escapeHtml(master.id) + '">📝 Оставить заявку</button>' +
                '</div>' +
            '</article>';
    }

    /* ============================================================
       Модальное окно заявки: фото (сжатие), голос, отправка FormData
       ============================================================ */

    var MAX_PHOTOS = 3;
    var MAX_VOICE_SECONDS = 60;
    var PHOTO_MAX_SIDE = 1280;
    var PHOTO_QUALITY = 0.8;

    function initLeadModal() {
        els.leadModal = document.getElementById('riLeadModal');
        if (!els.leadModal) return;

        els.leadFormWrap = document.getElementById('riLeadFormWrap');
        els.leadSuccess = document.getElementById('riLeadSuccess');
        els.leadFallback = document.getElementById('riLeadFallback');
        els.leadForm = document.getElementById('riLeadForm');
        els.leadTitle = document.getElementById('riLeadTitle');
        els.leadSubtitle = document.getElementById('riLeadSubtitle');
        els.leadDistrict = document.getElementById('riLeadDistrict');
        els.leadCategory = document.getElementById('riLeadCategory');
        els.leadDesc = document.getElementById('riLeadDesc');
        els.leadName = document.getElementById('riLeadName');
        els.leadPhone = document.getElementById('riLeadPhone');
        els.leadConsent = document.getElementById('riLeadConsent');
        els.leadSubmit = document.getElementById('riLeadSubmit');
        els.photoInput = document.getElementById('riLeadPhotos');
        els.photoPreviews = document.getElementById('riPhotoPreviews');
        els.voiceBtn = document.getElementById('riVoiceBtn');
        els.voiceRecording = document.getElementById('riVoiceRecording');
        els.voiceTimer = document.getElementById('riVoiceTimer');
        els.voiceStop = document.getElementById('riVoiceStop');
        els.voiceResult = document.getElementById('riVoiceResult');
        els.voiceAudio = document.getElementById('riVoiceAudio');
        els.voiceDelete = document.getElementById('riVoiceDelete');
        els.voiceHint = document.getElementById('riVoiceHint');

        var tgBot = (window.RI_CONFIG && window.RI_CONFIG.SUPPORT_TG_BOT) || 'https://t.me';
        var maxBot = (window.RI_CONFIG && window.RI_CONFIG.SUPPORT_MAX_BOT) || 'https://max.ru';
        var tgLink = document.getElementById('riFallbackTgLink');
        if (tgLink) tgLink.href = tgBot;
        ['riFallbackMaxLink', 'riSuccessMaxLink', 'riHeroMasterBtn', 'riFooterMasterBtn'].forEach(function (id) {
            var el = document.getElementById(id);
            if (el) el.href = maxBot;
        });

        // Открытие из карточек мастеров (персональная заявка)
        if (els.grid) {
            els.grid.addEventListener('click', function (e) {
                var btn = e.target.closest('[data-request]');
                if (!btn) return;
                var master = findMaster(btn.getAttribute('data-request-id'));
                openLeadModal(master || null);
            });
        }

        // Общие кнопки (Hero + панель фильтров): заявка «всем свободным мастерам района»
        ['riHeroLeadBtn', 'riHeroLeadBtnPlain', 'riPanelLeadBtn'].forEach(function (id) {
            var el = document.getElementById(id);
            if (el) el.addEventListener('click', function () { openLeadModal(null); });
        });

        // Закрытие
        var closeBtn = document.getElementById('riLeadClose');
        if (closeBtn) closeBtn.addEventListener('click', closeLeadModal);
        els.leadModal.addEventListener('click', function (e) {
            if (e.target === els.leadModal) closeLeadModal();
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape' && !els.leadModal.hasAttribute('hidden')) closeLeadModal();
        });
        var successClose = document.getElementById('riLeadSuccessClose');
        if (successClose) successClose.addEventListener('click', closeLeadModal);
        var retry = document.getElementById('riFallbackRetry');
        if (retry) retry.addEventListener('click', showLeadForm);

        // Чекбокс 152-ФЗ управляет активностью кнопки
        if (els.leadConsent && els.leadSubmit) {
            els.leadConsent.addEventListener('change', updateSubmitState);
        }

        // Маска телефона
        if (els.leadPhone) {
            els.leadPhone.addEventListener('input', function () {
                els.leadPhone.value = applyPhoneMask(els.leadPhone.value);
            });
        }

        // Фото
        if (els.photoInput) {
            els.photoInput.addEventListener('change', handlePhotos);
        }
        if (els.photoPreviews) {
            els.photoPreviews.addEventListener('click', function (e) {
                var removeBtn = e.target.closest('[data-photo-index]');
                if (!removeBtn) return;
                var index = parseInt(removeBtn.getAttribute('data-photo-index'), 10);
                var removed = lead.photoFiles.splice(index, 1)[0];
                if (removed && removed.previewUrl) URL.revokeObjectURL(removed.previewUrl);
                renderPhotoPreviews();
            });
        }

        // Голосовая запись
        if (els.voiceBtn) els.voiceBtn.addEventListener('click', startRecording);
        if (els.voiceStop) els.voiceStop.addEventListener('click', stopRecording);
        if (els.voiceDelete) els.voiceDelete.addEventListener('click', deleteRecording);

        // Отправка
        if (els.leadForm) els.leadForm.addEventListener('submit', submitLead);

        detectVoiceSupport();
        updateSubmitState();
    }

    function findMaster(id) {
        if (!id) return null;
        for (var i = 0; i < masters.length; i++) {
            if (masters[i].id === id) return masters[i];
        }
        return null;
    }

    /* ---------- Открытие / закрытие ---------- */
    function openLeadModal(master) {
        showLeadForm();
        lead.photoFiles = [];
        deleteVoiceBlob();
        renderPhotoPreviews();

        if (master) {
            els.leadTitle.textContent = 'Персональная заявка для ' + master.name;
            els.leadSubtitle.textContent = 'Заявка уйдёт этому мастеру: ' +
                (CATEGORY_LABELS[master.category] || master.category) +
                ' • районы: ' + (master.districts || []).join(', ');
            if (els.leadCategory) els.leadCategory.value = master.category || '';
            // Район: если у мастера один-единственный район — подставляем
            if (master.districts && master.districts.length === 1 && els.leadDistrict) {
                els.leadDistrict.value = master.districts[0];
            }
        } else {
            els.leadTitle.textContent = 'Быстрая заявка проверенным мастерам';
            els.leadSubtitle.textContent = 'Заявка уйдёт всем свободным мастерам вашего района';
        }

        els.leadModal.removeAttribute('hidden');
        document.body.style.overflow = 'hidden';
    }

    function closeLeadModal() {
        if (lead.recorder && lead.recorder.state === 'recording') {
            stopRecording();
        }
        stopTimer();
        els.leadModal.setAttribute('hidden', 'hidden');
        document.body.style.overflow = '';
    }

    function showLeadForm() {
        els.leadFormWrap.hidden = false;
        els.leadSuccess.hidden = true;
        els.leadFallback.hidden = true;
    }

    /* ---------- Телефон: маска +7 (___) ___-__-__ ---------- */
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

    function updateSubmitState() {
        if (!els.leadSubmit || !els.leadConsent) return;
        els.leadSubmit.disabled = !els.leadConsent.checked || lead.submitting;
    }

    /* ---------- Фото: выбор, сжатие, превью ---------- */
    function handlePhotos() {
        var input = els.photoInput;
        var files = Array.prototype.slice.call(input.files || []);
        input.value = '';

        var freeSlots = MAX_PHOTOS - lead.photoFiles.length;
        if (files.length > freeSlots) {
            files = files.slice(0, freeSlots);
        }

        var pending = files.length;
        if (!pending) return;

        files.forEach(function (file) {
            compressImage(file, function (blob, previewUrl) {
                if (blob && lead.photoFiles.length < MAX_PHOTOS) {
                    lead.photoFiles.push({ blob: blob, previewUrl: previewUrl });
                }
                pending--;
                if (pending === 0) renderPhotoPreviews();
            });
        });
    }

    /* Сжатие через canvas: max-сторона 1280px, image/jpeg, качество 0.8 */
    function compressImage(file, callback) {
        var url = URL.createObjectURL(file);
        var img = new Image();
        img.onload = function () {
            try {
                var w = img.naturalWidth, h = img.naturalHeight;
                var scale = Math.min(1, PHOTO_MAX_SIDE / Math.max(w, h));
                var canvas = document.createElement('canvas');
                canvas.width = Math.round(w * scale);
                canvas.height = Math.round(h * scale);
                var ctx = canvas.getContext('2d');
                ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
                canvas.toBlob(function (blob) {
                    URL.revokeObjectURL(url);
                    if (!blob) { callback(null, null); return; }
                    callback(blob, URL.createObjectURL(blob));
                }, 'image/jpeg', PHOTO_QUALITY);
            } catch (err) {
                URL.revokeObjectURL(url);
                callback(null, null);
            }
        };
        img.onerror = function () {
            URL.revokeObjectURL(url);
            callback(null, null);
        };
        img.src = url;
    }

    function renderPhotoPreviews() {
        if (!els.photoPreviews) return;
        var html = lead.photoFiles.map(function (photo, index) {
            return '<div class="ri-photo-item">' +
                '<img src="' + photo.previewUrl + '" alt="Фото ' + (index + 1) + '">' +
                '<button type="button" class="ri-photo-remove" data-photo-index="' + index + '" aria-label="Удалить фото">✕</button>' +
                '</div>';
        }).join('');
        els.photoPreviews.innerHTML = html;
    }

    /* ---------- Голосовая запись ---------- */
    function detectVoiceSupport() {
        var supported = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
        lead.voiceSupported = supported;
        if (!supported && els.voiceBtn) {
            els.voiceBtn.hidden = true;
            if (els.voiceHint) els.voiceHint.hidden = false;
        }
    }

    function startRecording() {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return;
        navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
            var mime = pickVoiceMime();
            var recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
            lead.recorder = recorder;
            lead.chunks = [];
            lead.seconds = 0;

            recorder.ondataavailable = function (e) {
                if (e.data && e.data.size) lead.chunks.push(e.data);
            };
            recorder.onstop = function () {
                stream.getTracks().forEach(function (track) { track.stop(); });
                var blob = new Blob(lead.chunks, { type: mime || 'audio/webm' });
                deleteVoiceBlob();
                lead.voiceBlob = blob;
                lead.voiceUrl = URL.createObjectURL(blob);
                els.voiceAudio.src = lead.voiceUrl;
                els.voiceRecording.hidden = true;
                els.voiceBtn.hidden = true;
                els.voiceResult.hidden = false;
            };

            recorder.start();
            els.voiceBtn.hidden = true;
            els.voiceResult.hidden = true;
            els.voiceRecording.hidden = false;
            els.voiceTimer.textContent = '0:00';
            startTimer();
        }).catch(function () {
            // Микрофон запрещён или недоступен — показываем подсказку, форму не ломаем
            if (els.voiceBtn) els.voiceBtn.hidden = true;
            if (els.voiceHint) {
                els.voiceHint.textContent = 'Нет доступа к микрофону. Прикрепите фото или опишите задачу текстом.';
                els.voiceHint.hidden = false;
            }
        });
    }

    function pickVoiceMime() {
        var candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg'];
        for (var i = 0; i < candidates.length; i++) {
            if (window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(candidates[i])) {
                return candidates[i];
            }
        }
        return '';
    }

    function startTimer() {
        stopTimer();
        lead.seconds = 0;
        lead.timerId = setInterval(function () {
            lead.seconds++;
            if (els.voiceTimer) els.voiceTimer.textContent = formatSeconds(lead.seconds);
            if (lead.seconds >= MAX_VOICE_SECONDS) stopRecording();
        }, 1000);
    }

    function stopTimer() {
        if (lead.timerId) {
            clearInterval(lead.timerId);
            lead.timerId = null;
        }
    }

    function formatSeconds(total) {
        var m = Math.floor(total / 60);
        var s = total % 60;
        return m + ':' + (s < 10 ? '0' : '') + s;
    }

    function stopRecording() {
        stopTimer();
        if (lead.recorder && lead.recorder.state === 'recording') {
            lead.recorder.stop();
        }
    }

    function deleteVoiceBlob() {
        if (lead.voiceUrl) {
            URL.revokeObjectURL(lead.voiceUrl);
        }
        lead.voiceBlob = null;
        lead.voiceUrl = null;
        if (els.voiceAudio) els.voiceAudio.removeAttribute('src');
        if (els.voiceResult) els.voiceResult.hidden = true;
        if (els.voiceRecording) els.voiceRecording.hidden = true;
        if (els.voiceBtn && lead.voiceSupported) els.voiceBtn.hidden = false;
    }

    function deleteRecording() {
        deleteVoiceBlob();
        if (els.voiceBtn) els.voiceBtn.hidden = false;
    }

    /* ---------- Отправка заявки ---------- */
    function submitLead(e) {
        e.preventDefault();
        if (lead.submitting) return;

        // Валидация телефона (минимум 10 цифр)
        var phoneValue = els.leadPhone ? els.leadPhone.value : '';
        if (phoneDigitsCount(phoneValue) < 10) {
            if (els.leadPhone) {
                els.leadPhone.style.borderColor = '#E53935';
                els.leadPhone.focus();
            }
            return;
        }
        if (els.leadPhone) els.leadPhone.style.borderColor = '';

        // Валидация обязательных полей
        if (!els.leadDistrict.value || !els.leadCategory.value) {
            if (!els.leadDistrict.value) els.leadDistrict.focus();
            else els.leadCategory.focus();
            return;
        }

        // Есть ли хотя бы один способ описания задачи
        var desc = els.leadDesc ? els.leadDesc.value.trim() : '';
        if (!desc && !lead.photoFiles.length && !lead.voiceBlob) {
            if (els.leadDesc) {
                els.leadDesc.style.borderColor = '#E53935';
                els.leadDesc.placeholder = 'Опишите задачу, прикрепите фото или запишите голос';
                els.leadDesc.focus();
            }
            return;
        }
        if (els.leadDesc) els.leadDesc.style.borderColor = '';

        var formData = new FormData();
        formData.append('name', els.leadName ? els.leadName.value.trim() : '');
        formData.append('phone', phoneValue);
        formData.append('district', els.leadDistrict.value);
        formData.append('category', els.leadCategory.value);
        formData.append('description', desc);

        var master = findMaster(currentLeadMasterId);
        if (master) {
            formData.append('master_id', master.id);
            formData.append('master_name', master.name);
        } else {
            formData.append('master_id', '');
            formData.append('master_name', 'Всем свободным мастерам района');
        }

        lead.photoFiles.forEach(function (photo) {
            formData.append('photos[]', photo.blob, 'photo-' + (lead.photoFiles.indexOf(photo) + 1) + '.jpg');
        });
        if (lead.voiceBlob) {
            var ext = (lead.voiceBlob.type || 'audio/webm').indexOf('mp4') !== -1 ? 'm4a' : 'webm';
            formData.append('voice', lead.voiceBlob, 'voice.' + ext);
        }

        setSubmitting(true);

        var apiUrl = ((window.RI_CONFIG && window.RI_CONFIG.API_BASE_URL) || '') + '/api/leads';
        fetch(apiUrl, { method: 'POST', body: formData })
            .then(function (response) {
                if (!response.ok) throw new Error('HTTP ' + response.status);
                return response;
            })
            .then(function () {
                setSubmitting(false);
                showLeadSuccess();
            })
            .catch(function (error) {
                // Безопасный fallback: сервер недоступен — ведём в Telegram-бот
                console.error('[ri] Ошибка отправки заявки:', error);
                setSubmitting(false);
                els.leadFormWrap.hidden = true;
                els.leadSuccess.hidden = true;
                els.leadFallback.hidden = false;
            });
    }

    var currentLeadMasterId = null;

    function setSubmitting(isSubmitting) {
        lead.submitting = isSubmitting;
        if (els.leadSubmit) {
            els.leadSubmit.disabled = isSubmitting || !(els.leadConsent && els.leadConsent.checked);
            els.leadSubmit.textContent = isSubmitting ? '⏳ Отправляем заявку...' : '📨 Отправить заявку';
        }
    }

    function showLeadSuccess() {
        els.leadFormWrap.hidden = true;
        els.leadFallback.hidden = true;
        els.leadSuccess.hidden = false;
    }

    // Определяем выбранного мастера при открытии модалки
    var _openLeadModal = openLeadModal;
    openLeadModal = function (master) {
        currentLeadMasterId = master ? master.id : null;
        _openLeadModal(master);
    };

    /* ---------- Публичное API для ИИ-виджета (ri-assistant.js) ----------
       window.RI_LEAD.open({ description, category, district }) — открывает форму
       быстрой заявки и подставляет сгенерированное ИИ техническое задание. */
    window.RI_LEAD = {
        open: function (preset) {
            preset = preset || {};
            openLeadModal(null);
            if (preset.category && els.leadCategory) {
                els.leadCategory.value = preset.category;
            }
            if (preset.district && els.leadDistrict) {
                els.leadDistrict.value = preset.district;
            }
            if (preset.description && els.leadDesc) {
                els.leadDesc.value = preset.description;
            }
            if (els.leadModal) els.leadModal.removeAttribute('hidden');
        }
    };
})();