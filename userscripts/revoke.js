// ==UserScript==
// @name         BizWar 一键倒序撤回决策 - 极速版
// @namespace    http://tampermonkey.net/
// @version      3.0
// @description  BizWar倒序自动撤回，使用Fetch直接请求撤回接口，无需页面刷新
// @author       ChatGPT
// @match        https://www.bizwar.cn/*
// @grant        none
// ==/UserScript==

(function () {
    'use strict';

    const STORAGE_KEY = 'bizwar_revoke_running';

    // ==============================
    // 参数
    // ==============================

    // 每次撤回之间的间隔
    // 建议不要设置为 0
    const REVOKE_DELAY = 10;

    // 初始获取页面等待时间
    const INIT_DELAY = 300;

    // 最大连续撤回次数保护
    const MAX_REVOKE_COUNT = 10000;


    let running = false;

    let revokeCount = 0;

    let currentPageHtml = null;


    console.log('[BizWar撤回助手] 极速版启动');


    // ==============================
    // 工具：等待
    // ==============================

    function sleep(ms) {
        return new Promise(resolve => {
            setTimeout(resolve, ms);
        });
    }


    // ==============================
    // 创建控制面板
    // ==============================

    function createPanel() {

        if (!document.body) {
            setTimeout(createPanel, 100);
            return;
        }

        if (
            document.getElementById(
                'bizwar_revoke_panel'
            )
        ) {
            return;
        }


        const box =
            document.createElement('div');


        box.id =
            'bizwar_revoke_panel';


        box.style.cssText = `
            position: fixed;
            right: 20px;
            top: 120px;

            z-index: 999999;

            width: 280px;

            background: #fff;
            color: #222;

            border: 1px solid #333;
            border-radius: 8px;

            padding: 14px;

            box-shadow: 0 4px 15px rgba(0,0,0,.25);

            font-size: 14px;

            user-select: none;
        `;


        box.innerHTML = `

            <div
                id="bizwar_panel_header"
                style="
                    font-weight: bold;
                    font-size: 16px;
                    margin-bottom: 12px;
                    cursor: move;
                "
            >
                BizWar 极速撤回助手
            </div>


            <div style="margin-bottom:10px;">

                <button
                    id="startRevoke"
                    style="
                        padding: 6px 12px;
                        margin-right: 6px;
                        cursor: pointer;
                    "
                >
                    开始倒序撤回
                </button>


                <button
                    id="stopRevoke"
                    style="
                        padding: 6px 12px;
                        cursor: pointer;
                    "
                >
                    停止
                </button>

            </div>


            <div
                id="status"
                style="
                    line-height: 1.6;
                    color: #666;
                    word-break: break-all;
                "
            >
                当前停止
            </div>

        `;


        document.body.appendChild(box);


        const status =
            document.getElementById(
                'status'
            );


        // ==============================
        // 开始
        // ==============================

        document
            .getElementById('startRevoke')
            .onclick = async function () {

                if (running) {
                    return;
                }


                running = true;

                revokeCount = 0;


                localStorage.setItem(
                    STORAGE_KEY,
                    '1'
                );


                status.innerHTML =
                    '正在初始化...';


                console.log(
                    '[BizWar撤回助手] 开始极速撤回'
                );


                try {

                    await startRevoke();

                } catch (error) {

                    console.error(
                        '[BizWar撤回助手] 发生错误:',
                        error
                    );


                    status.innerHTML =
                        '发生错误：' +
                        error.message;


                    stopRevoke();

                }

            };


        // ==============================
        // 停止
        // ==============================

        document
            .getElementById('stopRevoke')
            .onclick = function () {

                stopRevoke();

            };


        // ==============================
        // 拖动
        // ==============================

        const header =
            document.getElementById(
                'bizwar_panel_header'
            );


        let dragging = false;

        let offsetX = 0;

        let offsetY = 0;


        header.addEventListener(
            'mousedown',
            function (e) {

                dragging = true;

                offsetX =
                    e.clientX -
                    box.offsetLeft;

                offsetY =
                    e.clientY -
                    box.offsetTop;

            }
        );


        document.addEventListener(
            'mousemove',
            function (e) {

                if (!dragging) {
                    return;
                }


                box.style.left =
                    e.clientX -
                    offsetX +
                    'px';


                box.style.top =
                    e.clientY -
                    offsetY +
                    'px';


                box.style.right =
                    'auto';

            }
        );


        document.addEventListener(
            'mouseup',
            function () {

                dragging = false;

            }
        );

    }


    // ==============================
    // 停止
    // ==============================

    function stopRevoke() {

        running = false;


        localStorage.removeItem(
            STORAGE_KEY
        );


        const status =
            document.getElementById(
                'status'
            );


        if (status) {

            status.innerHTML =
                '已停止';

        }


        console.log(
            '[BizWar撤回助手] 已停止'
        );

    }


    // ==============================
    // 从HTML中找到最后一个撤回按钮
    // ==============================

    function findLastRevokeFromHtml(html) {

        const parser =
            new DOMParser();


        const doc =
            parser.parseFromString(
                html,
                'text/html'
            );


        const links =
            doc.querySelectorAll(
                'a[href*="/games/revoke"]'
            );


        console.log(
            '[BizWar撤回助手] 当前页面撤回按钮数量:',
            links.length
        );


        if (!links.length) {
            return null;
        }


        const btn =
            links[links.length - 1];


        return {
            href: new URL(
                btn.getAttribute('href'),
                location.origin
            ).href,

            text:
                btn.closest('tr')
                    ?.innerText
                    ?.replace(/\n+/g, ' ')
                    ?.trim()
                    ?.substring(0, 100)
                ||
                '未知决策'
        };

    }


    // ==============================
    // 获取当前页面
    // ==============================

    async function fetchDecisionPage() {

        console.log(
            '[BizWar撤回助手] 获取当前决策页面'
        );


        const response =
            await fetch(
                location.href,
                {
                    method: 'GET',

                    credentials: 'same-origin',

                    cache: 'no-store'
                }
            );


        if (!response.ok) {

            throw new Error(
                `获取决策页面失败：HTTP ${response.status}`
            );

        }


        return await response.text();

    }


    // ==============================
    // 请求撤回
    // ==============================

    async function revoke(url) {

        console.log(
            '[BizWar撤回助手] 请求撤回:',
            url
        );


        const response =
            await fetch(
                url,
                {
                    method: 'GET',

                    credentials: 'same-origin',

                    cache: 'no-store',

                    redirect: 'follow'
                }
            );


        console.log(
            '[BizWar撤回助手] 撤回响应:',
            response.status,
            response.url
        );


        if (!response.ok) {

            throw new Error(
                `撤回请求失败：HTTP ${response.status}`
            );

        }


        /*
         * 关键：
         *
         * BizWar 的 /games/revoke
         * 返回 302
         *
         * fetch 会自动跟随 302
         *
         * 最终 response 应该就是
         * /games/decision 页面
         *
         * 所以直接读取 HTML。
         */

        return await response.text();

    }


    // ==============================
    // 开始撤回
    // ==============================

    async function startRevoke() {

        revokeCount = 0;


        // ==============================
        // 第一次获取页面
        // ==============================

        await sleep(INIT_DELAY);


        if (!running) {
            return;
        }


        currentPageHtml =
            await fetchDecisionPage();


        while (running) {


            // 安全保护

            if (
                revokeCount >=
                MAX_REVOKE_COUNT
            ) {

                throw new Error(
                    '达到最大撤回次数保护'
                );

            }


            // ==============================
            // 从当前HTML寻找最后一个撤回
            // ==============================

            const revoke =
                findLastRevokeFromHtml(
                    currentPageHtml
                );


            // ==============================
            // 没有按钮
            // ==============================

            if (!revoke) {

                finish();

                return;

            }


            revokeCount++;


            const status =
                document.getElementById(
                    'status'
                );


            if (status) {

                status.innerHTML = `

                    <div>
                        正在撤回第
                        <b>${revokeCount}</b>
                        个
                    </div>

                    <div
                        style="
                            color:#1677ff;
                            margin-top:4px;
                        "
                    >
                        ${escapeHtml(revoke.text)}
                    </div>

                `;

            }


            console.log(
                `[BizWar撤回助手] 第 ${revokeCount} 次撤回`
            );


            // ==============================
            // 请求撤回
            // ==============================

            currentPageHtml =
                await revokeRequest(
                    revoke.href
                );


            if (!running) {
                return;
            }


            // ==============================
            // 小间隔
            // ==============================

            if (REVOKE_DELAY > 0) {

                await sleep(
                    REVOKE_DELAY
                );

            }

        }

    }


    // ==============================
    // 实际撤回请求
    // ==============================

    async function revokeRequest(url) {

        console.log(
            '[BizWar撤回助手] GET:',
            url
        );


        const response =
            await fetch(
                url,
                {
                    method: 'GET',

                    credentials: 'same-origin',

                    cache: 'no-store',

                    redirect: 'follow'
                }
            );


        if (!response.ok) {

            throw new Error(
                `撤回失败：HTTP ${response.status}`
            );

        }


        /*
         * 这里非常重要。
         *
         * 根据你截图：
         *
         * /games/revoke
         *       ↓
         * 302
         *       ↓
         * /games/decision
         *
         * fetch 会自动跟随。
         *
         * 所以这里拿到的就是
         * 最新的 decision 页面 HTML。
         */

        const html =
            await response.text();


        console.log(
            '[BizWar撤回助手] 撤回成功，已获得最新页面'
        );


        return html;

    }


    // ==============================
    // 完成
    // ==============================

    function finish() {

        running = false;


        localStorage.removeItem(
            STORAGE_KEY
        );


        const status =
            document.getElementById(
                'status'
            );


        if (status) {

            status.innerHTML = `
                <div style="color:green;">
                    ✓ 全部撤回完成
                </div>

                <div>
                    共撤回 ${revokeCount} 个决策
                </div>
            `;

        }


        console.log(
            `[BizWar撤回助手] 全部完成，共撤回 ${revokeCount} 个`
        );


        /*
         * 最后真正刷新一次页面。
         *
         * 撤回过程中不刷新，
         * 全部完成后再刷新。
         */

        setTimeout(
            () => {

                location.reload();

            },
            500
        );

    }


    // ==============================
    // HTML转义
    // ==============================

    function escapeHtml(text) {

        if (!text) {
            return '';
        }


        return text
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#039;');

    }


    // ==============================
    // 初始化
    // ==============================

    function init() {

        console.log(
            '[BizWar撤回助手] 初始化'
        );


        createPanel();


        /*
         * 这里故意不自动继续。
         *
         * 因为现在已经不需要页面刷新
         * 来维持撤回流程。
         *
         * 点击开始后一次性执行即可。
         */

    }


    if (
        document.readyState ===
        'loading'
    ) {

        document.addEventListener(
            'DOMContentLoaded',
            init
        );

    } else {

        init();

    }

})();