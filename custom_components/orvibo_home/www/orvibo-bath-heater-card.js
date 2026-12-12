/**
 * 此插件在mozzie1121/orvibohomebridge的插件上修改而来，若有冒犯请告知，将立即删除。原链接https://github.com/mozzie1121/orvibohomebridge
 *
 * ORVIBO 智能浴霸卡片（纯原生 JS，无第三方依赖）。
 *
 * 功能：
 *  - 7 个主机模式按钮网格（取暖/换气/吹风/干燥/沐浴/智能恒温/关闭），当前模式高亮
 *  - 照明开关（自动关联同设备照明子实体，可手动指定）
 *  - 恒温目标温度滑块（松手提交，仅智能恒温模式生效）
 *  - 实体自动发现：按 unique_id 前缀归类 + 按设备分组，零配置可用
 *
 * 用法（Lovelace 卡片）：
 *   type: custom:orvibo-bath-heater-card
 *   device_id: "<浴霸主机 device_id>"   # 可选，多台浴霸时指定，留空取实体最全的一台
 *   # 以下均为可选的高级覆盖，正常无需填写：
 *   mode_entity: select.xxx             # 运行模式 select 实体
 *   temp_entity: number.xxx             # 恒温目标温度 number 实体
 *   light_entity: light.xxx             # 照明 light 实体
 *   title: 主卫浴霸                      # 覆盖标题
 *
 * 设计约定（与集成 1.0.4 对齐）：
 *  - 模式统一走 select.select_option，选项为中文标签（取暖/换气/.../关闭）
 *  - 等状态回推：点击后不乐观更新，等实体 state 变化触发重渲染
 *  - 温度松手提交（change），避免拖动刷屏；照明走 light.turn_on/off
 *  - 逻辑全部复用现有实体，后端零改动
 */

const ORVIBO_PREFIX = "orvibo_home_";
const CARD_VERSION = "1.0.0";

// 7 个主机模式，与 const.py BATH_HEATER_SELECT_MODES 顺序一致
const BATH_MODES = ["取暖", "换气", "吹风", "干燥", "沐浴", "智能恒温", "关闭"];
// 每个模式的单字图标与主题色标识（用 HA 主题变量，不硬编码颜色）
const MODE_META = {
  "取暖":   { glyph: "暖", tone: "warm" },
  "换气":   { glyph: "换", tone: "cool" },
  "吹风":   { glyph: "吹", tone: "cool" },
  "干燥":   { glyph: "干", tone: "warm" },
  "沐浴":   { glyph: "沐", tone: "cool" },
  "智能恒温": { glyph: "智", tone: "smart" },
  "关闭":   { glyph: "关", tone: "off" },
};

class OrviboBathHeaterCard extends HTMLElement {
  constructor() {
    super();
    this._config = {};
    this._hass = null;
    this._entities = {};     // { mode, temp, light }
    this._deviceName = "";
    this._entitiesLoaded = false;
    this._lastReloadAt = 0;
    this._tempDraft = null;  // 滑块拖动中的临时值，松手前只显示不下发
    this.attachShadow({ mode: "open" });
  }

  static getStubConfig() {
    return {};
  }

  setConfig(config) {
    this._config = config || {};
    this._entitiesLoaded = false;
    this._tempDraft = null;
    this._loadEntities();
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._entitiesLoaded) {
      this._loadEntities();
    } else {
      // 实体缺失时周期性重查（应对集成晚于卡片加载）
      if (!this._entities.mode && Date.now() - this._lastReloadAt > 60000) {
        this._lastReloadAt = Date.now();
        this._entitiesLoaded = false;
        this._loadEntities();
        return;
      }
      this._render();
    }
  }

  getCardSize() {
    return 6;
  }

  async _loadEntities() {
    if (!this._hass) return;
    this._lastReloadAt = Date.now();
    try {
      const entities = await this._hass.callWS({ type: "config/entity_registry/list" });
      const devices = await this._hass.callWS({ type: "config/device_registry/list" });

      // 按 unique_id 归类：mode / temp / light（smart switch 是冗余入口，卡片不暴露）
      const bathDevices = {};   // device_id -> { mode, temp }
      const lightByDevice = {}; // device_id -> [entity_id]
      for (const ent of entities) {
        const uid = ent.unique_id || "";
        if (!uid.startsWith(ORVIBO_PREFIX)) continue;
        const eid = ent.entity_id;
        const devId = ent.device_id || "";

        let kind = null;
        if (uid.includes("bath_mode_select")) kind = "mode";
        else if (uid.includes("bath_target_temp")) kind = "temp";
        else if (uid.startsWith("orvibo_home_light_") && !uid.includes("clothes_horse")) kind = "light";

        if (kind === "light") {
          // 照明是独立子设备，先按自己的 device_id 归组，后面用双重兜底匹配主机
          const key = devId || uid;
          (lightByDevice[key] = lightByDevice[key] || []).push(eid);
          continue;
        }
        if (!kind || !devId) continue;
        bathDevices[devId] = bathDevices[devId] || {};
        bathDevices[devId][kind] = eid;
      }

      // 主机候选：必须有 mode 实体
      const candidates = Object.keys(bathDevices).filter((id) => bathDevices[id].mode);
      if (!candidates.length) {
        this._render();
        return;
      }

      // 选设备：显式 device_id 优先 -> 否则评分（temp 齐全者优先）
      const requested = this._config.device_id;
      let deviceId = requested && bathDevices[requested] && bathDevices[requested].mode
        ? requested
        : "";
      if (!deviceId) {
        let best = -1;
        for (const id of candidates) {
          const e = bathDevices[id];
          const score = (e.mode ? 2 : 0) + (e.temp ? 1 : 0);
          if (score > best) { best = score; deviceId = id; }
        }
      }

      const chosen = bathDevices[deviceId];
      this._entities.mode = this._config.mode_entity || chosen.mode;
      this._entities.temp = this._config.temp_entity || chosen.temp || null;

      // 照明双重兜底：先按主机 device_id 直接取；否则按 unique_id 尾部的设备号匹配
      let light = null;
      if (this._config.light_entity) {
        light = this._config.light_entity;
      } else if (lightByDevice[deviceId] && lightByDevice[deviceId].length) {
        light = lightByDevice[deviceId][0];
      } else {
        const hostSuffix = String(deviceId);
        for (const key of Object.keys(lightByDevice)) {
          if (key.includes(hostSuffix) || hostSuffix.includes(key)) {
            light = lightByDevice[key][0];
            break;
          }
        }
      }
      this._entities.light = light || null;

      // 设备名：优先配置 -> device registry -> 兜底
      const dev = devices.find((d) => d.id === deviceId);
      this._deviceName = this._config.title || (dev && dev.name) || "智能浴霸";
      this._entitiesLoaded = true;
    } catch (err) {
      console.error("ORVIBO bath heater card: 加载实体失败", err);
    }
    this._render();
  }

  _state(entityId) {
    if (!entityId || !this._hass) return null;
    const st = this._hass.states[entityId];
    return st ? st.state : null;
  }

  _escapeHtml(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  _callService(domain, service, data) {
    try {
      this._hass.callService(domain, service, data);
    } catch (err) {
      console.error("ORVIBO bath heater card: 服务调用失败", err);
    }
  }

  _render() {
    const root = this.shadowRoot;
    if (!this._hass) {
      root.innerHTML = '<ha-card style="padding:16px">ORVIBO 浴霸卡片</ha-card>';
      return;
    }
    if (!this._entitiesLoaded || !this._entities.mode) {
      root.innerHTML = '<ha-card style="padding:16px">未找到浴霸设备：请确认集成已加载，或在卡片配置中指定 device_id</ha-card>';
      return;
    }

    const e = this._entities;
    const modeState = this._state(e.mode); // select.state 即中文模式标签
    const online = modeState !== null && modeState !== "unavailable" && modeState !== "unknown";
    const tempState = e.temp ? this._state(e.temp) : null;
    const hasTemp = tempState !== null && tempState !== "unavailable" && tempState !== "unknown";
    const lightState = e.light ? this._state(e.light) : null;
    const hasLight = lightState !== null && lightState !== "unavailable";
    const lightOn = lightState === "on";
    const isSmart = modeState === "智能恒温";

    const shownTemp = this._tempDraft !== null
      ? this._tempDraft
      : (hasTemp ? tempState : "--");

    const modeButtons = BATH_MODES.map((label) => {
      const meta = MODE_META[label];
      const active = modeState === label;
      return `<button class="mode ${active ? "active" : ""}" data-mode="${label}" ${online ? "" : "disabled"}>
        <span class="glyph tone-${meta.tone}">${meta.glyph}</span>
        <span class="mlabel">${label}</span>
      </button>`;
    }).join("");

    root.innerHTML = `
      <ha-card>
        <div class="header">
          <div>
            <div class="title">${this._escapeHtml(this._deviceName)}</div>
            <div class="subtitle">当前模式 · ${this._escapeHtml(online ? modeState : "离线")}</div>
          </div>
          <div class="badge ${online ? "on" : "off"}">${online ? "在线" : "离线"}</div>
        </div>

        <div class="temp-row">
          <div class="temp-value"><span class="temp-num">${this._escapeHtml(shownTemp)}</span><span class="temp-unit">°</span></div>
          <div class="temp-note">恒温目标${hasTemp ? " · 16–35°C" : ""}</div>
        </div>

        <div class="grid">${modeButtons}</div>

        ${hasTemp ? `
        <div class="slider-row ${isSmart ? "" : "dim"}">
          <div class="sec-title">恒温目标温度</div>
          <input id="bath-temp" type="range" min="16" max="35" step="1"
                 value="${this._escapeHtml(shownTemp === "--" ? 26 : shownTemp)}" ${online ? "" : "disabled"}>
          <div class="slider-note">${isSmart ? "松手下发 · 智能恒温模式下生效" : "非恒温模式 · 数值仅供查看"}</div>
        </div>` : ""}

        ${hasLight ? `
        <div class="light-row">
          <div>
            <div class="sec-title">照明</div>
            <div class="light-state">${lightOn ? "已开启" : "已关闭"}</div>
          </div>
          <button class="switch ${lightOn ? "on" : ""}" id="bath-light" ${online ? "" : "disabled"}>
            <span class="knob"></span>
          </button>
        </div>` : ""}

        <div class="ver">orvibo-bath-heater-card v${CARD_VERSION}</div>
      </ha-card>
      <style>
        ha-card { padding: 16px; font-size: 14px; }
        .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
        .title { font-size: 18px; font-weight: 600; color: var(--primary-text-color); }
        .subtitle { color: var(--secondary-text-color); font-size: 12px; margin-top: 2px; }
        .badge { padding: 4px 10px; border-radius: 12px; font-size: 12px; }
        .badge.on { background: var(--primary-color); color: var(--text-primary-color); }
        .badge.off { background: var(--disabled-color, var(--secondary-background-color)); color: var(--secondary-text-color); }
        .temp-row { display: flex; align-items: baseline; gap: 10px; margin-bottom: 14px; }
        .temp-num { font-size: 30px; font-weight: 600; color: var(--primary-text-color); }
        .temp-unit { font-size: 18px; color: var(--secondary-text-color); }
        .temp-note { font-size: 12px; color: var(--secondary-text-color); }
        .grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-bottom: 14px; }
        .mode {
          display: flex; flex-direction: column; align-items: center; justify-content: center;
          gap: 4px; padding: 10px 2px; border-radius: 12px; cursor: pointer;
          background: var(--secondary-background-color); color: var(--primary-text-color);
          border: 1px solid var(--divider-color);
        }
        .mode:hover:not([disabled]) { border-color: var(--primary-color); }
        .mode[disabled] { opacity: 0.5; cursor: not-allowed; }
        .mode.active { background: var(--primary-color); color: var(--text-primary-color); border-color: var(--primary-color); }
        .glyph { font-size: 20px; font-weight: 600; line-height: 1; }
        .mode.active .glyph { color: var(--text-primary-color); }
        .tone-warm { color: var(--accent-color, var(--primary-color)); }
        .tone-cool { color: var(--primary-color); }
        .tone-smart { color: var(--accent-color, var(--primary-color)); }
        .tone-off { color: var(--secondary-text-color); }
        .mlabel { font-size: 12px; }
        .slider-row { border-top: 1px solid var(--divider-color); padding-top: 12px; margin-bottom: 12px; }
        .slider-row.dim { opacity: 0.6; }
        .sec-title { font-size: 13px; font-weight: 600; color: var(--primary-text-color); margin-bottom: 6px; }
        input[type="range"] { width: 100%; box-sizing: border-box; }
        .slider-note { font-size: 11px; color: var(--secondary-text-color); margin-top: 4px; }
        .light-row { display: flex; justify-content: space-between; align-items: center;
                     border-top: 1px solid var(--divider-color); padding-top: 12px; }
        .light-state { font-size: 12px; color: var(--secondary-text-color); }
        .switch {
          position: relative; width: 44px; height: 24px; border-radius: 12px; cursor: pointer;
          background: var(--secondary-background-color); border: 1px solid var(--divider-color);
          transition: background 0.15s;
        }
        .switch[disabled] { opacity: 0.5; cursor: not-allowed; }
        .switch.on { background: var(--primary-color); border-color: var(--primary-color); }
        .knob {
          position: absolute; top: 2px; left: 2px; width: 18px; height: 18px; border-radius: 50%;
          background: var(--primary-text-color); transition: transform 0.15s;
        }
        .switch.on .knob { transform: translateX(20px); }
        .ver { margin-top: 10px; font-size: 10px; color: var(--secondary-text-color); opacity: 0.6; text-align: right; }
      </style>
    `;

    // 事件绑定：模式按钮（等状态回推，不乐观更新）
    root.querySelectorAll("button.mode").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!online) return;
        const label = btn.getAttribute("data-mode");
        this._callService("select", "select_option", { entity_id: e.mode, option: label });
      });
    });

    // 温度滑块：input 只更新显示，change（松手）才下发
    const slider = root.querySelector("#bath-temp");
    if (slider) {
      slider.addEventListener("input", (ev) => {
        this._tempDraft = ev.target.value;
        const num = root.querySelector(".temp-num");
        if (num) num.textContent = this._tempDraft;
      });
      slider.addEventListener("change", (ev) => {
        const value = Number(ev.target.value);
        this._tempDraft = null;
        this._callService("number", "set_value", { entity_id: e.temp, value });
      });
    }

    // 照明开关
    const lightBtn = root.querySelector("#bath-light");
    if (lightBtn) {
      lightBtn.addEventListener("click", () => {
        if (!online) return;
        this._callService("light", lightOn ? "turn_off" : "turn_on", { entity_id: e.light });
      });
    }
  }
}

if (!customElements.get("orvibo-bath-heater-card")) {
  customElements.define("orvibo-bath-heater-card", OrviboBathHeaterCard);
}
window.customCards = window.customCards || [];
window.customCards.push({
  type: "orvibo-bath-heater-card",
  name: "ORVIBO 智能浴霸",
  description: "7 模式 + 恒温 + 照明，实体自动发现、零配置可用",
  preview: false,
});
