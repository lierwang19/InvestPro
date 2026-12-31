<template>
  <div class="nav-bv-page">
    <!-- Top Toolbar: Baseline controls on left, Help button on right -->
    <div class="page-header">
      <div class="header-controls">
        <span class="control-label">起点基准日</span>
        <el-date-picker
          v-model="baselineDate"
          type="date"
          value-format="YYYY-MM-DD"
          placeholder="起点基准日"
          :clearable="false"
          style="width: 150px"
          @change="handleManualDateChange"
        />

        <el-button-group class="preset-group">
          <el-button
            v-for="p in presets"
            :key="p.key"
            size="default"
            :type="activePreset === p.key ? 'primary' : 'default'"
            @click="applyPreset(p.key)"
          >
            {{ p.label }}
          </el-button>
        </el-button-group>
      </div>

      <div class="header-right">
        <el-button plain size="default" @click="showGuideDialog = true">
          30秒看懂本页
        </el-button>
      </div>
    </div>

    <!-- Gentle Notices -->
    <div v-if="notices.length > 0" class="notices-wrap">
      <el-alert
        v-for="(n, idx) in notices"
        :key="idx"
        :title="n.text"
        :type="n.type"
        :closable="false"
        show-icon
        class="notice-item"
      />
    </div>

    <div v-loading="loading" class="content-body">
      <el-empty v-if="!loading && (!data || !data.series || data.series.length === 0)" description="暂无足够净值数据" />

      <template v-else-if="summary">
        <!-- Plain-English Health Check Banner -->
        <div class="diagnosis-banner">
          <div class="diagnosis-head">
            <span class="diagnosis-badge">大数投资实盘体检</span>
            <span class="diagnosis-range">统计区间：{{ summary.start_date }} 至 {{ summary.end_date }}（{{ summary.years }} 年）</span>
          </div>
          <div class="diagnosis-list">
            <div v-for="(item, idx) in diagnosisItems" :key="idx" class="diagnosis-item">
              <span class="diag-tag" :class="item.tone">{{ item.tag }}</span>
              <span class="diag-text" v-html="item.html"></span>
            </div>
          </div>
        </div>

        <!-- 4 Plain-English Core Cards -->
        <div class="kpi-grid">
          <!-- Card 1: Buy 1 RMB -> How much Net Assets -->
          <div class="kpi-card card-discount" :class="discountTone">
            <div class="kpi-top">
              <span class="kpi-label">每花 1 元买股票，买到多少真家底</span>
              <span class="pill" :class="discountBadge.tone">{{ discountBadge.text }}</span>
            </div>
            <div class="kpi-value-row">
              <span class="kpi-value" :class="discountTone">
                {{ summary.bv_per_1rmb !== null ? summary.bv_per_1rmb.toFixed(2) + ' 元' : '--' }}
              </span>
              <span class="kpi-sub-note" v-if="summary.tbv_per_1rmb !== null">
                扣商誉仍值 {{ summary.tbv_per_1rmb.toFixed(2) }} 元
              </span>
            </div>
            <!-- Labeled horizontal comparison bars: MV vs BV -->
            <div class="mv-bv-compare" v-if="summary.mv_a_now > 0 && summary.bv_a_now > 0">
              <div class="bar-row">
                <span class="bar-label">持仓市值</span>
                <div class="bar-track">
                  <div class="bar-fill mv" :style="{ width: card1Bars.mvPct + '%' }"></div>
                </div>
                <span class="bar-num">{{ fmtWan(summary.mv_a_now, false) }}</span>
              </div>
              <div class="bar-row">
                <span class="bar-label">持股净资产</span>
                <div class="bar-track">
                  <div class="bar-fill bv" :class="discountTone" :style="{ width: card1Bars.bvPct + '%' }"></div>
                </div>
                <span class="bar-num" :class="discountTone">{{ fmtWan(summary.bv_a_now, false) }}</span>
              </div>
            </div>
            <div class="kpi-meta card1-footer">
              <strong :class="discountTone">
                {{ summary.safety_margin >= 0 ? '安全垫 ' : '溢价 ' }}{{ fmtWan(summary.safety_margin) }}
              </strong>
              <span v-if="summary.pb_stock !== null">
                PB {{ summary.pb_stock.toFixed(2) }}
                <template v-if="pbMarketRatio !== null">（A股整体的 {{ pbMarketRatio }}%）</template>
              </span>
            </div>
          </div>

          <!-- Card 2: Return vs CSI 300 -->
          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-label">区间真实收益（剔除转账本金干扰）</span>
              <span v-if="summary.excess_ret_pct !== null" class="pill" :class="summary.excess_ret_pct >= 0 ? 'gain' : 'loss'">
                {{ summary.excess_ret_pct >= 0 ? '跑赢' : '跑输' }}沪深300 {{ fmtPct(Math.abs(summary.excess_ret_pct), 1) }}
              </span>
            </div>
            <div class="kpi-value-row">
              <span class="kpi-value" :class="numClass(summary.nav_ret_pct)">
                {{ fmtPct(summary.nav_ret_pct) }}
              </span>
              <span class="kpi-sub-note" v-if="summary.nav_cagr_pct !== null">
                年化 {{ fmtPct(summary.nav_cagr_pct) }}
              </span>
              <span class="kpi-sub-note" v-else>
                共 {{ summary.trading_days }} 个交易日
              </span>
            </div>
            <!-- Labeled comparison bars matching Chart 1 colors (Blue = Account, Amber = CSI 300) -->
            <div class="mv-bv-compare" v-if="summary.h00300_ret_pct !== null">
              <div class="bar-row">
                <span class="bar-label">我的账户</span>
                <div class="bar-track">
                  <div class="bar-fill mv" :style="{ width: card2Bars.myPct + '%' }"></div>
                </div>
                <span class="bar-num" :class="numClass(summary.nav_ret_pct)">{{ fmtPct(summary.nav_ret_pct, 1) }}</span>
              </div>
              <div class="bar-row">
                <span class="bar-label">沪深300</span>
                <div class="bar-track">
                  <div class="bar-fill bench" :style="{ width: card2Bars.benchPct + '%' }"></div>
                </div>
                <span class="bar-num" :class="numClass(summary.h00300_ret_pct)">{{ fmtPct(summary.h00300_ret_pct, 1) }}</span>
              </div>
            </div>
            <div class="kpi-meta card1-footer">
              <span>最大回撤 <strong>{{ summary.max_drawdown.pct.toFixed(1) }}%</strong></span>
              <span v-if="summary.benchmark_max_drawdown">
                沪深300 {{ summary.benchmark_max_drawdown.pct.toFixed(1) }}%
              </span>
            </div>
          </div>

          <!-- Card 3: Underlying Net Assets Compounding -->
          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-label">持股净资产复利增长（无现金稀释）</span>
              <span class="pill" :class="summary.goodwill_pct < 10 ? 'good' : summary.goodwill_pct > 20 ? 'warn' : 'neutral'">
                {{ summary.goodwill_pct < 10 ? `组合中商誉仅占比 ${summary.goodwill_pct.toFixed(1)}%` : `组合中商誉占比 ${summary.goodwill_pct.toFixed(1)}%` }}
              </span>
            </div>
            <div class="kpi-value-row">
              <span class="kpi-value" :class="numClass(summary.bv_ret_pct)">
                {{ fmtPct(summary.bv_ret_pct) }}
              </span>
              <span class="kpi-sub-note" v-if="summary.bv_cagr_pct !== null">
                年化 {{ fmtPct(summary.bv_cagr_pct) }}
              </span>
              <span class="kpi-sub-note" v-else-if="summary.tbv_ret_pct !== null">
                扣商誉 {{ fmtPct(summary.tbv_ret_pct, 1) }}
              </span>
            </div>
            <!-- Labeled comparison bars matching Chart 1 colors (Green = My BV, Purple = A-share Equity) -->
            <div class="mv-bv-compare" v-if="aEqRetPct !== null">
              <div class="bar-row">
                <span class="bar-label">持股净资产</span>
                <div class="bar-track">
                  <div class="bar-fill bv good" :style="{ width: card3Bars.myPct + '%' }"></div>
                </div>
                <span class="bar-num" :class="numClass(summary.bv_ret_pct)">{{ fmtPct(summary.bv_ret_pct, 1) }}</span>
              </div>
              <div class="bar-row">
                <span class="bar-label">A股净资产</span>
                <div class="bar-track">
                  <div class="bar-fill aeq" :style="{ width: card3Bars.aEqPct + '%' }"></div>
                </div>
                <span class="bar-num" :class="numClass(aEqRetPct)">{{ fmtPct(aEqRetPct, 1) }}</span>
              </div>
            </div>
            <div class="kpi-meta card1-footer">
              <span v-if="summary.rebalance.total_days > 0">
                换股多攒净资产 <strong :class="numClass(summary.rebalance.total_bv_gain)">{{ fmtYuan(summary.rebalance.total_bv_gain) }}</strong>
              </span>
              <span v-else>换股多攒净资产 暂无同日调仓</span>
              <el-button
                v-if="summary.rebalance.top_examples.length > 0"
                link
                type="primary"
                size="small"
                style="font-size: 13.5px"
                @click="showRebalanceDialog = true"
              >
                查看样例
              </el-button>
            </div>
          </div>

          <!-- Card 4: Dashu 3-Layer Return Attribution -->
          <div class="kpi-card">
            <div class="kpi-top">
              <span class="kpi-label">这笔收益是从哪来的？（大数三层）</span>
              <span class="pill" :class="attrSummary.tone">{{ attrSummary.badge }}</span>
            </div>
            <div class="mv-bv-compare attr-bars">
              <div class="bar-row">
                <span class="bar-label attr-label">① 企业内生复利</span>
                <div class="bar-track">
                  <div class="bar-fill bv good" :style="{ width: card4Bars.orgPct + '%' }"></div>
                </div>
                <span class="bar-num" :class="numClass(summary.attribution.organic_bv_pct)">
                  {{ fmtPct(summary.attribution.organic_bv_pct, 1) }}
                </span>
              </div>
              <div class="bar-row">
                <span class="bar-label attr-label">② 估值均值回归</span>
                <div class="bar-track">
                  <div class="bar-fill mv" :style="{ width: card4Bars.pbPct + '%' }"></div>
                </div>
                <span class="bar-num" :class="numClass(summary.attribution.pb_change_pct)">
                  {{ fmtPct(summary.attribution.pb_change_pct, 1) }}
                </span>
              </div>
              <div class="bar-row">
                <span class="bar-label attr-label">③ 组合调仓仓位</span>
                <div class="bar-track">
                  <div class="bar-fill ops-bar" :style="{ width: card4Bars.opsPct + '%' }"></div>
                </div>
                <span class="bar-num" :class="numClass(summary.attribution.portfolio_ops_pct)">
                  {{ fmtPct(summary.attribution.portfolio_ops_pct, 1) }}
                </span>
              </div>
            </div>
            <div class="kpi-meta attr-summary-line">
              <span v-if="!summary.attribution.incomplete && summary.attribution.exec_pct !== null && summary.attribution.cash_fee_pct !== null">
                ③ = 现金仓位与税费 <strong :class="numClass(summary.attribution.cash_fee_pct)">{{ fmtPct(summary.attribution.cash_fee_pct, 1) }}</strong>
                · 日内执行 <strong :class="numClass(summary.attribution.exec_pct)">{{ fmtPct(summary.attribution.exec_pct, 1) }}</strong>
              </span>
              <span v-else>
                {{ attrSummary.conclusion }}<template v-if="summary.attribution.incomplete">（含空仓/建仓区间，③ 暂不细分）</template>
              </span>
            </div>
          </div>
        </div>

        <!-- Collapsible Pro Quant Metrics Bar -->
        <div class="pro-panel">
          <div class="pro-panel-header" @click="showProMetrics = !showProMetrics">
            <span class="pro-title">
              进阶量化体检（份额净值 · XIRR 与回撤区间 · 持仓 ROE 与亏损拖累排查）
            </span>
            <el-button link type="primary" size="default" style="font-size: 13.5px">
              {{ showProMetrics ? '收起体检 ▴' : '展开体检 ▾' }}
            </el-button>
          </div>
          <div v-show="showProMetrics" class="pro-groups">
            <!-- Group 1: Unit NAV & Valuation Base -->
            <div class="pro-group-card">
              <div class="pro-group-title">份额净值与估值底座</div>
              <div class="pro-kv">
                <span class="pro-k">账户单位净值 (NAV)</span>
                <span class="pro-v">{{ summary.nav_end.toFixed(4) }} <small class="pro-note">基准日=1.0000</small></span>
              </div>
              <div class="pro-kv">
                <span class="pro-k">每份净资产 (BV / 扣商誉 tBV)</span>
                <span class="pro-v">
                  {{ summary.bv_end !== null ? summary.bv_end.toFixed(4) : '--' }} /
                  {{ summary.tbv_end !== null ? summary.tbv_end.toFixed(4) : '--' }}
                </span>
              </div>
              <div class="pro-kv">
                <span class="pro-k">持仓 PB / 含现金综合 PB</span>
                <span class="pro-v">
                  {{ summary.pb_stock !== null ? summary.pb_stock.toFixed(4) : '--' }} /
                  {{ summary.pb_all !== null ? summary.pb_all.toFixed(4) : '--' }}
                </span>
              </div>
              <div class="pro-kv">
                <span class="pro-k">扣商誉有形安全垫</span>
                <span class="pro-v" :class="summary.tangible_safety_margin >= 0 ? 'good-text' : 'warn-text'">
                  {{ fmtWan(summary.tangible_safety_margin) }}
                </span>
              </div>
            </div>

            <!-- Group 2: XIRR & Drawdown Windows -->
            <div class="pro-group-card">
              <div class="pro-group-title">实际到手年化与抗跌区间</div>
              <div class="pro-kv">
                <span class="pro-k">资金加权年化 (XIRR)</span>
                <span class="pro-v" :class="numClass(summary.xirr_pct)">
                  {{ summary.xirr_pct !== null ? fmtPct(summary.xirr_pct) : '--' }}
                  <small class="pro-note">含转账时点</small>
                </span>
              </div>
              <div class="pro-kv">
                <span class="pro-k">账户最大回撤</span>
                <span class="pro-v">
                  {{ summary.max_drawdown.pct.toFixed(2) }}%
                  <small class="pro-note" v-if="summary.max_drawdown.peak_date && summary.max_drawdown.trough_date">
                    {{ summary.max_drawdown.peak_date }} ~ {{ summary.max_drawdown.trough_date }}
                  </small>
                </span>
              </div>
              <div class="pro-kv">
                <span class="pro-k">沪深300最大回撤</span>
                <span class="pro-v">
                  {{ summary.benchmark_max_drawdown ? summary.benchmark_max_drawdown.pct.toFixed(2) + '%' : '--' }}
                  <small class="pro-note" v-if="summary.benchmark_max_drawdown?.peak_date && summary.benchmark_max_drawdown?.trough_date">
                    {{ summary.benchmark_max_drawdown.peak_date }} ~ {{ summary.benchmark_max_drawdown.trough_date }}
                  </small>
                </span>
              </div>
              <div class="pro-kv">
                <span class="pro-k">换股正增厚胜率</span>
                <span class="pro-v">
                  {{ summary.rebalance.positive_days }} / {{ summary.rebalance.total_days }} 次
                  <el-button
                    v-if="summary.rebalance.top_examples.length > 0"
                    link
                    type="primary"
                    size="small"
                    style="margin-left: 6px; font-size: 13px"
                    @click.stop="showRebalanceDialog = true"
                  >
                    查看 Top5
                  </el-button>
                </span>
              </div>
            </div>

            <!-- Group 3: Portfolio ROE & Top Loss Drags -->
            <div class="pro-group-card">
              <div class="pro-group-title">持仓盈利能力体检 (ROE TTM)</div>
              <div class="pro-kv">
                <span class="pro-k">持仓中位数 ROE</span>
                <span class="pro-v good-text">
                  {{ fmtOptPct(summary.roe?.median) }}
                  <small class="pro-note">抗极值干扰</small>
                </span>
              </div>
              <div class="pro-kv">
                <span class="pro-k">净资产加权 / 市值加权</span>
                <span class="pro-v">
                  {{ fmtOptPct(summary.roe?.equity_weighted) }} / {{ fmtOptPct(summary.roe?.mv_weighted) }}
                </span>
              </div>
              <div class="pro-kv">
                <span class="pro-k">剔除前 3 大亏损股后</span>
                <span class="pro-v">{{ fmtOptPct(summary.roe?.ex_top3_loss) }}</span>
              </div>
              <div class="pro-drags" v-if="summary.roe?.top3_drags?.length">
                <span class="pro-k">主要利润拖累：</span>
                <div class="drag-chips">
                  <span v-for="d in summary.roe.top3_drags" :key="d.ts_code" class="drag-chip">
                    {{ d.name }} ({{ fmtWan(d.ttm_profit) }})
                  </span>
                </div>
              </div>
              <div class="pro-kv" v-else>
                <span class="pro-k">主要利润拖累</span>
                <span class="pro-v good-text">当前无显著亏损拖累股</span>
              </div>
            </div>
          </div>
        </div>

        <!-- Chart 1: Main Compounding Chart -->
        <div class="chart-card">
          <div class="chart-header">
            <div class="chart-title-wrap">
              <h3>图 1 · 核心验证：买股票就是买净资产</h3>
              <span class="chart-hint">
                {{ chart1Mode === 'raw'
                  ? '看图口诀：蓝线（每份家底）在红线（我的净值）上方 = 打折买资产，两条线之间的缝隙就是安全垫；蓝线稳步抬高，短期回调不用慌。'
                  : '看图口诀：全部从起点 1.00 同时起跑，红线是我的账户、蓝线是底层净资产，直接比谁的长期复利跑得更快（已剔除银证转账；A股整体含新股IPO扩容）。' }}
              </span>
            </div>
            <el-radio-group v-model="chart1Mode" size="small" @change="renderCharts">
              <el-radio-button value="raw">净值 vs 净资产</el-radio-button>
              <el-radio-button value="norm">同起点走势对比</el-radio-button>
            </el-radio-group>
          </div>
          <div ref="chart1Ref" class="chart-canvas main-chart"></div>
          <div class="chart-footnote">
            口径说明：账户净值与净资产复利已通过份额法剔除外部银证转账；原始值模式下大额转入现金会短暂拉近红线与蓝线、现金扫货破净股会拉开安全垫，属正常数学效应；港股按不复权收盘价计市值，综合净资产暂按 PB=1.0 占位。
          </div>
        </div>

        <!-- Chart 2: Valuation PB Comparison -->
        <div class="chart-card">
          <div class="chart-header">
            <div class="chart-title-wrap">
              <h3>图 2 · 估值纪律：我比全市场买得便宜多少？</h3>
              <span class="chart-hint">
                看图口诀：红线（我的持仓）越贴近底部、离蓝线（A股整体）越远，说明低估纪律守得越好；虚线为 A 股 20 年历史分位（
                <template v-if="data?.market?.pb_percentiles">
                  低估20%={{ data.market.pb_percentiles.p20?.toFixed(2) }} ·
                  中位50%={{ data.market.pb_percentiles.p50?.toFixed(2) }} ·
                  高估80%={{ data.market.pb_percentiles.p80?.toFixed(2) }}
                </template>
                ）。
              </span>
            </div>
          </div>
          <div ref="chart2Ref" class="chart-canvas sub-chart"></div>
        </div>

        <!-- Chart 3: Absolute Wealth -->
        <div class="chart-card">
          <div class="chart-header">
            <div class="chart-title-wrap">
              <h3>图 3 · 真金白银家底：跌的时候，我的家底变厚了吗？</h3>
              <span class="chart-hint">
                看图口诀：最舒服的多头排列是「蓝线(背后公司家底) &gt; 红线(我的总市值) &gt; 绿线(掏出的本金)」。
              </span>
            </div>
            <div class="wealth-pills">
              <span class="w-pill green">累计投入 {{ fmtWan(summary.cum_cf_now, false) }}</span>
              <span class="w-pill red">当前市值 {{ fmtWan(summary.total_assets_now, false) }}</span>
              <span class="w-pill blue">背后净资产 {{ fmtWan(summary.total_bv_now, false) }}</span>
            </div>
          </div>
          <div ref="chart3Ref" class="chart-canvas sub-chart"></div>
        </div>
      </template>
    </div>

    <!-- 30-second Guide Dialog -->
    <el-dialog v-model="showGuideDialog" title="30 秒看懂「账户净值分析」" width="680px" class="guide-dialog">
      <div class="guide-body">
        <div class="guide-step">
          <h4>1. 为什么要画「蓝线（底层净资产）」？</h4>
          <p>大数投资的核心是<strong>“买股票就是买净资产”</strong>。股价短期受情绪影响上蹿下跳（红线），但上市公司每年赚的钱会实打实沉淀到净资产里（蓝线）。只要蓝线一直在往上走，哪怕短期股价回调，你的真实家底也在变厚。</p>
        </div>
        <div class="guide-step">
          <h4>2. 怎么看图 1 的两条线？</h4>
          <p>在「净值 vs 净资产」模式下：<strong>蓝线压在红线上方</strong>，说明你正在打折买净资产（PB &lt; 1），两条线之间的空隙就是你的安全垫；如果红线跑到了蓝线上方，说明在溢价买股（PB &gt; 1）。切换到「同起点走势对比」可将所有曲线统一归一化为 1.00，直观对比长期复利增速。</p>
        </div>
        <div class="guide-step">
          <h4>3. 怎么对比「用大数投资前 vs 后」？</h4>
          <p>直接在页面左上方切换<strong>起点基准日</strong>（例如把 A-01 分别切到「开户至今」和「2023起」或 2018-01-02），即可瞬间对比不同时期的收益、回撤和估值纪律变化。系统采用公募基金同款<strong>份额法</strong>，你中途转入或转出资金都不会干扰净值真实涨跌。</p>
        </div>
      </div>
    </el-dialog>

    <!-- Rebalance Examples Dialog -->
    <el-dialog v-model="showRebalanceDialog" title="高 PB 换低 PB 调仓增厚样例（Top 5）" width="760px">
      <el-table :data="summary?.rebalance?.top_examples || []" size="small" stripe>
        <el-table-column prop="date" label="日期" width="110" />
        <el-table-column label="卖出标的 (PB)" min-width="200">
          <template #default="{ row }">
            <span v-for="(s, idx) in row.sells" :key="idx" class="trade-chip sell">
              {{ s.name }}({{ s.pb ?? '--' }})
            </span>
          </template>
        </el-table-column>
        <el-table-column label="买入标的 (PB)" min-width="200">
          <template #default="{ row }">
            <span v-for="(b, idx) in row.buys" :key="idx" class="trade-chip buy">
              {{ b.name }}({{ b.pb ?? '--' }})
            </span>
          </template>
        </el-table-column>
        <el-table-column label="即时净资产增厚" width="145" align="right">
          <template #default="{ row }">
            <span :class="numClass(row.net_bv_gain)">
              {{ fmtYuan(row.net_bv_gain) }} ({{ fmtPct(row.pct_per_share, 3) }})
            </span>
          </template>
        </el-table-column>
      </el-table>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { ElMessage } from 'element-plus'
import api from '../api'
import { useAccountStore } from '../stores/account'
import echarts, { type ECharts } from '../utils/echarts'

defineOptions({ name: 'NavBvCompound' })

const CONNECT_GROUP = 'nav-bv-compound-group'

const accountStore = useAccountStore()
const { accounts, currentAccountId } = storeToRefs(accountStore)

const baselineDate = ref<string>('2023-01-03')
const activePreset = ref<string>('dashu2023')
const chart1Mode = ref<'raw' | 'norm'>('raw')
const showProMetrics = ref<boolean>(false)
const showGuideDialog = ref<boolean>(false)
const showRebalanceDialog = ref<boolean>(false)
const loading = ref<boolean>(false)
const data = ref<any>(null)

const chart1Ref = ref<HTMLDivElement | null>(null)
const chart2Ref = ref<HTMLDivElement | null>(null)
const chart3Ref = ref<HTMLDivElement | null>(null)
let chart1: ECharts | null = null
let chart2: ECharts | null = null
let chart3: ECharts | null = null
let requestSeq = 0

const presets = [
  { key: 'inception', label: '开户至今' },
  { key: 'dashu2023', label: '2023起' },
  { key: '5y', label: '近5年' },
  { key: '3y', label: '近3年' },
  { key: '1y', label: '近1年' },
  { key: 'ytd', label: '今年以来' },
]

const summary = computed(() => data.value?.summary || null)

const discountTone = computed(() => {
  const pb = summary.value?.pb_stock
  if (pb === null || pb === undefined) return 'neutral'
  return pb < 1.0 ? 'good' : 'warn'
})

const discountBadge = computed(() => {
  const pb = summary.value?.pb_stock
  if (pb === null || pb === undefined) return { text: '暂无股票', tone: 'neutral' }
  if (pb < 0.85) return { text: `${(pb * 10).toFixed(1)} 折深度破净`, tone: 'good' }
  if (pb < 1.0) return { text: `${(pb * 10).toFixed(1)} 折破净买入`, tone: 'good' }
  if (pb <= 1.5) return { text: `${pb.toFixed(2)} 倍合理估值`, tone: 'neutral' }
  return { text: `${pb.toFixed(2)} 倍溢价买入`, tone: 'warn' }
})

const pbMarketRatio = computed(() => {
  const pb = summary.value?.pb_stock
  const apb = summary.value?.a_pb_now
  if (pb === null || pb === undefined || !apb || apb <= 0) return null
  return Math.round((pb / apb) * 100)
})

const card1Bars = computed(() => {
  const mv = summary.value?.mv_a_now || 0
  const bv = summary.value?.bv_a_now || 0
  const maxVal = Math.max(mv, bv, 1)
  return {
    mvPct: Math.max(4, Math.round((mv / maxVal) * 100)),
    bvPct: Math.max(4, Math.round((bv / maxVal) * 100)),
  }
})

const card2Bars = computed(() => {
  const my = Math.abs(summary.value?.nav_ret_pct ?? 0)
  const bench = Math.abs(summary.value?.h00300_ret_pct ?? 0)
  const maxVal = Math.max(my, bench, 1)
  return {
    myPct: Math.max(6, Math.round((my / maxVal) * 100)),
    benchPct: Math.max(6, Math.round((bench / maxVal) * 100)),
  }
})

const aEqRetPct = computed<number | null>(() => {
  const series = data.value?.series
  if (!Array.isArray(series) || series.length === 0) return null
  const last = series[series.length - 1]
  if (last?.a_eq_norm === null || last?.a_eq_norm === undefined) return null
  return +((last.a_eq_norm - 1) * 100).toFixed(2)
})

const card3Bars = computed(() => {
  const my = Math.abs(summary.value?.bv_ret_pct ?? 0)
  const aeq = Math.abs(aEqRetPct.value ?? 0)
  const maxVal = Math.max(my, aeq, 1)
  return {
    myPct: Math.max(6, Math.round((my / maxVal) * 100)),
    aEqPct: Math.max(6, Math.round((aeq / maxVal) * 100)),
  }
})

const card4Bars = computed(() => {
  const a = summary.value?.attribution
  const org = Math.abs(a?.organic_bv_pct ?? 0)
  const pb = Math.abs(a?.pb_change_pct ?? 0)
  const ops = Math.abs(a?.portfolio_ops_pct ?? 0)
  const maxVal = Math.max(org, pb, ops, 1)
  return {
    orgPct: org > 0 ? Math.max(6, Math.round((org / maxVal) * 100)) : 0,
    pbPct: pb > 0 ? Math.max(6, Math.round((pb / maxVal) * 100)) : 0,
    opsPct: ops > 0 ? Math.max(6, Math.round((ops / maxVal) * 100)) : 0,
  }
})

const attrSummary = computed(() => {
  const a = summary.value?.attribution
  const org = a?.organic_bv_pct
  const pb = a?.pb_change_pct
  const ops = a?.portfolio_ops_pct
  if (org === null || org === undefined || pb === null || pb === undefined) {
    return { badge: '三层拆解', tone: 'neutral', conclusion: '按企业内生复利、估值均值回归与组合调仓仓位拆解' }
  }
  const fundamental = (org || 0) + (ops || 0)
  if (fundamental > 0 && pb <= 0) {
    return { badge: '内生+调仓驱动', tone: 'good', conclusion: '收益来自企业内生复利与低估调仓，估值尚未透支' }
  }
  if (org > 0 && pb > 0) {
    return { badge: '戴维斯双击', tone: 'good', conclusion: '同时享受到企业净资产复利与市场估值修复' }
  }
  if (fundamental <= 0 && pb > 0) {
    return { badge: '估值拉动为主', tone: 'warn', conclusion: '区间收益主要靠估值抬升，需关注底层净资产质量' }
  }
  return { badge: '估值阶段承压', tone: 'warn', conclusion: '区间估值回落，可结合基准日对比大数投资前后差异' }
})

const diagnosisItems = computed(() => {
  const s = summary.value
  if (!s) return []
  const items: Array<{ tag: string; tone: string; html: string }> = []

  // 1. Buy stock = buy net assets
  if (s.pb_stock !== null && s.bv_per_1rmb !== null) {
    if (s.pb_stock < 1.0) {
      items.push({
        tag: '买得划算',
        tone: 'good',
        html: `每花 <b>1 元</b>买股票，换回了 <b>${s.bv_per_1rmb.toFixed(2)} 元</b> 公司净资产（相当于 <b>${(s.pb_stock * 10).toFixed(1)} 折</b>），手握 <b>${fmtWan(s.safety_margin)}</b> 净资产安全垫。`,
      })
    } else {
      items.push({
        tag: '溢价持仓',
        tone: 'warn',
        html: `当前股票仓位按 <b>${s.pb_stock.toFixed(2)} 倍 PB</b> 估值，每花 1 元仅对应 <b>${s.bv_per_1rmb.toFixed(2)} 元</b> 净资产，暂无破净安全垫（差额 ${fmtWan(s.safety_margin)}）。`,
      })
    }
  }

  // 2. Where return came from
  const navStr = fmtPct(s.nav_ret_pct, 1)
  const excessPart =
    s.excess_ret_pct !== null
      ? `（${s.excess_ret_pct >= 0 ? '跑赢' : '跑输'}沪深300含分红 <b>${fmtPct(Math.abs(s.excess_ret_pct), 1)}</b>）`
      : ''
  const bvG = s.attribution?.bv_growth_pct
  const pbG = s.attribution?.pb_change_pct
  let driverText = ''
  if (bvG !== null && bvG !== undefined && pbG !== null && pbG !== undefined) {
    if (bvG > 0 && pbG <= 0) {
      driverText = `主力来自<b>底层净资产扎实复利（${fmtPct(bvG, 1)}）</b>，市场估值还在压制（${fmtPct(pbG, 1)}），后续仍有估值修复空间。`
    } else if (bvG > 0 && pbG > 0) {
      driverText = `享受了<b>净资产复利（${fmtPct(bvG, 1)}）</b>与<b>估值抬升（${fmtPct(pbG, 1)}）</b>的双重收益。`
    } else if (bvG <= 0 && s.nav_ret_pct < 0) {
      driverText = `期间底层净资产变动 <b>${fmtPct(bvG, 1)}</b>，估值变动 <b>${fmtPct(pbG, 1)}</b>（可将基准日调至转向大数投资节点进行前后对比）。`
    } else {
      driverText = `底层净资产变动 <b>${fmtPct(bvG, 1)}</b>，市场估值变动 <b>${fmtPct(pbG, 1)}</b>。`
    }
  }
  items.push({
    tag: s.nav_ret_pct >= 0 ? '复利赚钱' : '阶段承压',
    tone: s.nav_ret_pct >= 0 ? 'good' : 'warn',
    html: `所选区间账户净值 <b>${navStr}</b>${excessPart}，${driverText}`,
  })

  // 3. Valuation discipline vs A-share overall
  const pcts = data.value?.market?.pb_percentiles
  if (s.a_pb_now !== null && pcts?.p20 && pcts?.p50 && pcts?.p80) {
    let mktZone = '历史中位区'
    let zoneTone = 'neutral'
    if (s.a_pb_now <= pcts.p20) {
      mktZone = '历史低估区（低于 20% 分位）'
      zoneTone = 'good'
    } else if (s.a_pb_now >= pcts.p80) {
      mktZone = '历史高估区（高于 80% 分位）'
      zoneTone = 'warn'
    }
    const ratioPart =
      s.pb_stock !== null
        ? `你的组合纯股 PB 仅为全市场的 <b>${((s.pb_stock / s.a_pb_now) * 100).toFixed(0)}%</b>`
        : ''
    items.push({
      tag: '估值位置',
      tone: zoneTone,
      html: `当前 A 股整体 PB 为 <b>${s.a_pb_now.toFixed(2)}</b>，处于<b>${mktZone}</b>；${ratioPart}。`,
    })
  }

  return items
})

const notices = computed(() => {
  const list: Array<{ type: 'info' | 'warning'; text: string }> = []
  if (!data.value) return list
  if (data.value.baseline_adjusted && data.value.baseline_adjust_reason) {
    list.push({ type: 'warning', text: data.value.baseline_adjust_reason })
  }
  const dq = data.value.summary?.data_quality
  if (dq) {
    if (dq.truncated_reason) {
      list.push({ type: 'warning', text: dq.truncated_reason })
    }
    if (Array.isArray(dq.terminal_mismatches) && dq.terminal_mismatches.length > 0) {
      list.push({
        type: 'warning',
        text: `检测到账本/快照期末持仓对账差异：${dq.terminal_mismatches.slice(0, 3).join('；')}`,
      })
    }
    if (dq.max_uncovered_pct > 5) {
      const hkNote = dq.has_hk_holdings ? `，当前港股占比 ${dq.hk_mv_pct}%` : ''
      const earlyNote =
        dq.min_a_stocks < 10 && dq.max_a_stocks >= 30
          ? `；早期持股较少（最少 ${dq.min_a_stocks} 只），后期已分散至 ${dq.max_a_stocks} 只`
          : `（期间持有 A 股 ${dq.min_a_stocks}~${dq.max_a_stocks} 只）`
      list.push({
        type: 'info',
        text: `数据口径提示：区间内约有 ${dq.avg_uncovered_pct}% 的持仓属于无财报品种（如港股、可转债、基金或已退市股${hkNote}），计算总净资产时已按 1 倍市净率保守估算，不影响 A 股主仓位估值判断${earlyNote}。`,
      })
    } else if (dq.has_hk_holdings) {
      list.push({
        type: 'info',
        text: `数据口径提示：当前含少量港股（占比 ${dq.hk_mv_pct}%），总净资产按 1 倍市净率保守估算；持仓市净率仅统计已覆盖的 A 股（${dq.min_a_stocks}~${dq.max_a_stocks} 只）。`,
      })
    }
    if (dq.max_unverified_ann_pct > 5) {
      list.push({
        type: 'info',
        text: `早期历史说明：区间内有少量早期财报缺少精确公告日（最高占 ${dq.max_unverified_ann_pct}%），已按法定最晚披露日保守处理，避免提前透支未来数据。`,
      })
    }
  }
  return list
})

function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '--'
  return `${v >= 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function fmtOptPct(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '--'
  return `${v.toFixed(2)}%`
}

function fmtWan(v: number | null | undefined, withSign = true): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '--'
  const w = v / 10000
  return `${withSign && w >= 0 ? '+' : ''}${w.toFixed(2)} 万`
}

function fmtYuan(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '--'
  return `${v >= 0 ? '+' : ''}${Math.round(v).toLocaleString()} 元`
}

function numClass(v: number | null | undefined): string {
  if (v === null || v === undefined) return ''
  return v >= 0 ? 'positive' : 'negative'
}

function resolveBaselineForPreset(key: string): string | undefined {
  if (key === 'inception') return undefined
  if (key === 'dashu2023') return '2023-01-03'
  if (key === '5y') return 'relative:5y'
  if (key === '3y') return 'relative:3y'
  if (key === '1y') return 'relative:1y'
  if (key === 'ytd') return 'relative:ytd'
  return baselineDate.value || undefined
}

function applyPreset(key: string) {
  activePreset.value = key
  const bl = resolveBaselineForPreset(key)
  baselineDate.value = bl && !bl.startsWith('relative:') ? bl : ''
  fetchData(bl)
}

function handleManualDateChange() {
  activePreset.value = ''
  fetchData(baselineDate.value || undefined)
}

async function fetchData(explicitBaseline?: string) {
  const accId = currentAccountId.value
  if (!accId) return
  const seq = ++requestSeq
  loading.value = true
  try {
    const params: Record<string, string> = { account_id: accId }
    const bl = explicitBaseline !== undefined ? explicitBaseline : resolveBaselineForPreset(activePreset.value)
    if (bl) params.baseline = bl
    const res = await api.get('/api/assets/nav-bv-series', { params })
    if (seq !== requestSeq || accId !== currentAccountId.value) return
    if (res.data?.status === 'success') {
      const hasSeries = Array.isArray(res.data.series) && res.data.series.length > 0
      if (!hasSeries) {
        disposeCharts()
      }
      data.value = res.data
      if (res.data.baseline_effective) {
        baselineDate.value = res.data.baseline_effective
      }
      if (hasSeries) {
        await nextTick()
        if (seq !== requestSeq || accId !== currentAccountId.value) return
        renderCharts()
      }
    }
  } catch (err: any) {
    if (seq !== requestSeq || accId !== currentAccountId.value) return
    disposeCharts()
    data.value = null
    ElMessage.error(err?.response?.data?.detail || '加载账户净值分析数据失败')
  } finally {
    if (seq === requestSeq) {
      loading.value = false
    }
  }
}

function disposeCharts() {
  chart1?.dispose()
  chart2?.dispose()
  chart3?.dispose()
  chart1 = null
  chart2 = null
  chart3 = null
}

function renderCharts() {
  const series = data.value?.series || []
  if (!series.length) return

  const dates = series.map((d: any) => d.date)
  const axisTextColor = '#475569'
  const splitLineColor = 'rgba(100, 116, 139, 0.16)'
  const baseTooltip = {
    trigger: 'axis',
    axisPointer: { type: 'cross', label: { backgroundColor: '#334155', fontSize: 12.5 } },
    backgroundColor: 'rgba(15, 23, 42, 0.94)',
    borderColor: '#334155',
    padding: [10, 14],
    textStyle: { color: '#f1f5f9', fontSize: 13.5 },
  }

  // Chart 1
  if (chart1Ref.value) {
    if (chart1 && chart1.getDom() !== chart1Ref.value) {
      chart1.dispose()
      chart1 = null
    }
    if (!chart1) {
      chart1 = echarts.init(chart1Ref.value)
      chart1.group = CONNECT_GROUP
    }
    const isRaw = chart1Mode.value === 'raw'
    const c1Series: any[] = isRaw
      ? [
          {
            name: '我的账户净值',
            type: 'line',
            data: series.map((d: any) => d.nav),
            showSymbol: false,
            lineStyle: { width: 2.6, color: '#dc2626', cap: 'round', join: 'round' },
            itemStyle: { color: '#dc2626' },
            z: 4,
          },
          {
            name: '每份公司净资产',
            type: 'line',
            data: series.map((d: any) => d.bv),
            showSymbol: false,
            lineStyle: { width: 2.4, color: '#1d4ed8', cap: 'round', join: 'round' },
            itemStyle: { color: '#1d4ed8' },
            areaStyle: {
              color: {
                type: 'linear',
                x: 0,
                y: 0,
                x2: 0,
                y2: 1,
                colorStops: [
                  { offset: 0, color: 'rgba(37, 99, 235, 0.12)' },
                  { offset: 1, color: 'rgba(37, 99, 235, 0.01)' },
                ],
              },
            },
            z: 2,
          },
          {
            name: '扣商誉有形净资产',
            type: 'line',
            data: series.map((d: any) => d.tbv),
            showSymbol: false,
            lineStyle: { width: 1.6, color: '#0284c7', cap: 'round', join: 'round' },
            itemStyle: { color: '#0284c7' },
            z: 1,
          },
        ]
      : [
          {
            name: '我的账户净值',
            type: 'line',
            data: series.map((d: any) => d.nav_norm),
            showSymbol: false,
            lineStyle: { width: 2.8, color: '#dc2626', cap: 'round', join: 'round' },
            itemStyle: { color: '#dc2626' },
            z: 5,
            markLine: {
              symbol: 'none',
              silent: true,
              lineStyle: { color: '#cbd5e1', type: 'solid', width: 1.2 },
              label: { formatter: '1.00 起跑线', color: '#475569', fontSize: 12, fontWeight: 600 },
              data: [{ yAxis: 1.0 }],
            },
          },
          {
            name: '底层净资产复利(无稀释)',
            type: 'line',
            data: series.map((d: any) => d.bv_norm),
            showSymbol: false,
            lineStyle: { width: 2.4, color: '#1d4ed8', cap: 'round', join: 'round' },
            itemStyle: { color: '#1d4ed8' },
            z: 4,
          },
          {
            name: '沪深300(含分红)',
            type: 'line',
            data: series.map((d: any) => d.h00300_norm),
            showSymbol: false,
            lineStyle: { width: 2.0, color: '#d97706', cap: 'round', join: 'round' },
            itemStyle: { color: '#d97706' },
            z: 3,
          },
          {
            name: 'A股整体市值(含扩容)',
            type: 'line',
            data: series.map((d: any) => d.a_mv_norm),
            showSymbol: false,
            lineStyle: { width: 1.6, color: '#64748b', cap: 'round', join: 'round' },
            itemStyle: { color: '#64748b' },
            z: 2,
          },
          {
            name: 'A股整体净资产(含扩容)',
            type: 'line',
            data: series.map((d: any) => d.a_eq_norm),
            showSymbol: false,
            lineStyle: { width: 1.7, color: '#7c3aed', cap: 'round', join: 'round' },
            itemStyle: { color: '#7c3aed' },
            z: 1,
          },
        ]

    chart1.setOption(
      {
        animation: false,
        tooltip: {
          ...baseTooltip,
          formatter: (params: any) => {
            if (!Array.isArray(params) || !params.length) return ''
            const idx = params[0].dataIndex
            const pt = series[idx]
            const lines = [`<div style="font-weight:700;margin-bottom:6px">${params[0].axisValue}</div>`]
            for (const p of params) {
              const valStr = p.value !== null && p.value !== undefined ? Number(p.value).toFixed(4) : '--'
              lines.push(
                `<div style="display:flex;justify-content:space-between;gap:16px;line-height:1.7"><span>${p.marker}${p.seriesName}</span><b>${valStr}</b></div>`
              )
            }
            if (isRaw && pt?.pb_all) {
              const discountText =
                pt.pb_all < 1 ? `${(pt.pb_all * 10).toFixed(1)} 折` : `${pt.pb_all.toFixed(2)} 倍溢价`
              lines.push(
                `<div style="margin-top:6px;padding-top:6px;border-top:1px solid rgba(148,163,184,0.3);color:#93c5fd">当日综合市净率：<b>${pt.pb_all.toFixed(3)}</b>（${discountText}）</div>`
              )
            }
            return lines.join('')
          },
        },
        legend: { top: 4, itemGap: 20, itemWidth: 18, itemHeight: 3, icon: 'roundRect', textStyle: { color: axisTextColor, fontSize: 13 } },
        grid: { left: 62, right: isRaw ? 32 : 84, top: 44, bottom: 56 },
        xAxis: { type: 'category', data: dates, axisLabel: { color: axisTextColor, fontSize: 13 } },
        yAxis: {
          type: 'value',
          scale: true,
          axisLabel: { color: axisTextColor, fontSize: 13 },
          splitLine: { lineStyle: { color: splitLineColor } },
        },
        dataZoom: [
          { type: 'inside', xAxisIndex: 0 },
          { type: 'slider', xAxisIndex: 0, height: 22, bottom: 8, textStyle: { color: axisTextColor, fontSize: 12 } },
        ],
        series: c1Series,
      },
      true
    )
  }

  // Chart 2: PB comparison with PB=1.0 discount zone & high-contrast percentile lines
  if (chart2Ref.value) {
    if (chart2 && chart2.getDom() !== chart2Ref.value) {
      chart2.dispose()
      chart2 = null
    }
    if (!chart2) {
      chart2 = echarts.init(chart2Ref.value)
      chart2.group = CONNECT_GROUP
    }
    const pcts = data.value?.market?.pb_percentiles || {}
    const markLines: any[] = [
      {
        yAxis: 1.0,
        name: '破净线 1.00',
        lineStyle: { color: '#059669', type: 'solid', width: 1.5 },
        label: { formatter: '{b}', color: '#065f46', fontWeight: 700, fontSize: 12.5 },
      },
    ]
    if (pcts.p20) {
      markLines.push({
        yAxis: pcts.p20,
        name: `低估20% (${pcts.p20.toFixed(2)})`,
        lineStyle: { color: '#0d9488', type: [4, 4], width: 1.2 },
        label: { formatter: '{b}', color: '#0f766e', fontWeight: 600, fontSize: 12 },
      })
    }
    if (pcts.p50) {
      markLines.push({
        yAxis: pcts.p50,
        name: `中位50% (${pcts.p50.toFixed(2)})`,
        lineStyle: { color: '#d97706', type: [4, 4], width: 1.2 },
        label: { formatter: '{b}', color: '#b45309', fontWeight: 600, fontSize: 12 },
      })
    }
    if (pcts.p80) {
      markLines.push({
        yAxis: pcts.p80,
        name: `高估80% (${pcts.p80.toFixed(2)})`,
        lineStyle: { color: '#e11d48', type: [4, 4], width: 1.2 },
        label: { formatter: '{b}', color: '#be123c', fontWeight: 600, fontSize: 12 },
      })
    }

    chart2.setOption(
      {
        animation: false,
        tooltip: baseTooltip,
        legend: { top: 4, itemGap: 20, itemWidth: 18, itemHeight: 3, icon: 'roundRect', textStyle: { color: axisTextColor, fontSize: 13 } },
        grid: { left: 62, right: 118, top: 42, bottom: 34 },
        xAxis: { type: 'category', data: dates, axisLabel: { color: axisTextColor, fontSize: 13 } },
        yAxis: {
          type: 'value',
          scale: true,
          axisLabel: { color: axisTextColor, fontSize: 13 },
          splitLine: { lineStyle: { color: splitLineColor } },
        },
        dataZoom: [{ type: 'inside', xAxisIndex: 0 }],
        series: [
          {
            name: '我的持仓市净率(PB)',
            type: 'line',
            data: series.map((d: any) => d.pb_stock),
            showSymbol: false,
            lineStyle: { width: 2.6, color: '#dc2626', cap: 'round', join: 'round' },
            itemStyle: { color: '#dc2626' },
            z: 4,
          },
          {
            name: 'A股整体市净率(PB)',
            type: 'line',
            data: series.map((d: any) => d.a_pb),
            showSymbol: false,
            lineStyle: { width: 2.1, color: '#2563eb', cap: 'round', join: 'round' },
            itemStyle: { color: '#2563eb' },
            z: 2,
            markArea: {
              silent: true,
              itemStyle: { color: 'rgba(5, 150, 105, 0.06)' },
              data: [[{ yAxis: 0 }, { yAxis: 1.0 }]],
            },
            markLine: {
              symbol: 'none',
              silent: true,
              data: markLines,
            },
          },
        ],
      },
      true
    )
  }

  // Chart 3: Absolute wealth with auto-computed profit & safety margin in tooltip
  if (chart3Ref.value) {
    if (chart3 && chart3.getDom() !== chart3Ref.value) {
      chart3.dispose()
      chart3 = null
    }
    if (!chart3) {
      chart3 = echarts.init(chart3Ref.value)
      chart3.group = CONNECT_GROUP
    }
    chart3.setOption(
      {
        animation: false,
        tooltip: {
          ...baseTooltip,
          formatter: (params: any) => {
            if (!Array.isArray(params) || !params.length) return ''
            const idx = params[0].dataIndex
            const pt = series[idx]
            const lines = [`<div style="font-weight:700;margin-bottom:6px">${params[0].axisValue}</div>`]
            for (const p of params) {
              const valStr = p.value !== null && p.value !== undefined ? `${Number(p.value).toFixed(2)} 万` : '--'
              lines.push(
                `<div style="display:flex;justify-content:space-between;gap:16px;line-height:1.7"><span>${p.marker}${p.seriesName}</span><b>${valStr}</b></div>`
              )
            }
            if (pt) {
              const profitW = (pt.total_assets - pt.cum_cf) / 10000
              const padW = (pt.total_bv - pt.total_assets) / 10000
              const pColor = profitW >= 0 ? '#fca5a5' : '#6ee7b7'
              const padColor = padW >= 0 ? '#93c5fd' : '#fcd34d'
              lines.push(
                `<div style="margin-top:6px;padding-top:6px;border-top:1px solid rgba(148,163,184,0.3);display:flex;flex-direction:column;gap:3px">` +
                  `<div style="display:flex;justify-content:space-between;gap:16px"><span>账面累计盈亏</span><b style="color:${pColor}">${profitW >= 0 ? '+' : ''}${profitW.toFixed(2)} 万</b></div>` +
                  `<div style="display:flex;justify-content:space-between;gap:16px"><span>净资产安全垫</span><b style="color:${padColor}">${padW >= 0 ? '+' : ''}${padW.toFixed(2)} 万</b></div>` +
                  `</div>`
              )
            }
            return lines.join('')
          },
        },
        legend: { top: 4, itemGap: 20, itemWidth: 18, itemHeight: 3, icon: 'roundRect', textStyle: { color: axisTextColor, fontSize: 13 } },
        grid: { left: 62, right: 32, top: 42, bottom: 34 },
        xAxis: { type: 'category', data: dates, axisLabel: { color: axisTextColor, fontSize: 13 } },
        yAxis: {
          type: 'value',
          name: '万元',
          nameTextStyle: { color: axisTextColor, fontSize: 12.5 },
          scale: true,
          axisLabel: { color: axisTextColor, fontSize: 13 },
          splitLine: { lineStyle: { color: splitLineColor } },
        },
        dataZoom: [{ type: 'inside', xAxisIndex: 0 }],
        series: [
          {
            name: '我的账面总市值(含现金)',
            type: 'line',
            data: series.map((d: any) => +(d.total_assets / 10000).toFixed(2)),
            showSymbol: false,
            lineStyle: { width: 2.5, color: '#dc2626', cap: 'round', join: 'round' },
            itemStyle: { color: '#dc2626' },
            z: 4,
          },
          {
            name: '背后公司净资产(含现金)',
            type: 'line',
            data: series.map((d: any) => +(d.total_bv / 10000).toFixed(2)),
            showSymbol: false,
            lineStyle: { width: 2.4, color: '#1d4ed8', cap: 'round', join: 'round' },
            itemStyle: { color: '#1d4ed8' },
            areaStyle: {
              color: {
                type: 'linear',
                x: 0,
                y: 0,
                x2: 0,
                y2: 1,
                colorStops: [
                  { offset: 0, color: 'rgba(37, 99, 235, 0.11)' },
                  { offset: 1, color: 'rgba(37, 99, 235, 0.01)' },
                ],
              },
            },
            z: 2,
          },
          {
            name: '累计净投入本金',
            type: 'line',
            data: series.map((d: any) => +(d.cum_cf / 10000).toFixed(2)),
            showSymbol: false,
            lineStyle: { width: 2.0, color: '#059669', cap: 'round', join: 'round' },
            itemStyle: { color: '#059669' },
            z: 1,
          },
        ],
      },
      true
    )
  }

  echarts.connect(CONNECT_GROUP)
}

function handleResize() {
  chart1?.resize()
  chart2?.resize()
  chart3?.resize()
}

watch(currentAccountId, (newId, oldId) => {
  if (newId && newId !== oldId) {
    disposeCharts()
    data.value = null
    if (activePreset.value) {
      const bl = resolveBaselineForPreset(activePreset.value)
      baselineDate.value = bl && !bl.startsWith('relative:') ? bl : ''
      fetchData(bl)
    } else {
      fetchData()
    }
  }
})

onMounted(async () => {
  window.addEventListener('resize', handleResize)
  if (!accounts.value.length) {
    await accountStore.fetchAccounts()
  }
  if (currentAccountId.value) {
    await fetchData()
  }
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
  disposeCharts()
})
</script>

<style scoped>
.nav-bv-page {
  padding: 20px 24px 36px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.page-header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}
.header-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.control-label {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--text-secondary);
}
.header-right {
  display: flex;
  align-items: center;
}
.notices-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.notice-item {
  border-radius: 8px;
}
.notice-item :deep(.el-alert__title) {
  font-size: 13.5px;
  line-height: 1.6;
}
.diagnosis-banner {
  background: linear-gradient(135deg, rgba(16, 185, 129, 0.08), rgba(59, 130, 246, 0.06));
  border: 1px solid rgba(16, 185, 129, 0.28);
  border-radius: 12px;
  padding: 14px 18px;
  margin-bottom: 14px;
}
.diagnosis-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
  gap: 8px;
}
.diagnosis-badge {
  font-size: 15px;
  font-weight: 700;
  color: #047857;
  letter-spacing: 0.3px;
}
.diagnosis-range {
  font-size: 13.5px;
  color: var(--text-secondary);
}
.diagnosis-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.diagnosis-item {
  display: flex;
  align-items: baseline;
  gap: 10px;
  font-size: 14.5px;
  line-height: 1.65;
  color: var(--text-color);
}
.diag-tag {
  flex-shrink: 0;
  font-size: 13.5px;
  font-weight: 600;
  padding: 3px 11px;
  border-radius: 999px;
}
.diag-tag.good,
.pill.good {
  background: #dcfce7;
  color: #065f46;
  border: 1px solid rgba(6, 95, 70, 0.18);
}
.diag-tag.warn,
.pill.warn {
  background: #fef3c7;
  color: #92400e;
  border: 1px solid rgba(146, 64, 14, 0.18);
}
.diag-tag.neutral,
.pill.neutral {
  background: rgba(100, 116, 139, 0.12);
  color: #475569;
}
.pill.gain {
  background: #fee2e2;
  color: #b91c1c;
  border: 1px solid rgba(185, 28, 28, 0.18);
}
.pill.loss {
  background: #dcfce7;
  color: #065f46;
  border: 1px solid rgba(6, 95, 70, 0.18);
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 12px;
}
@media (max-width: 1280px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.kpi-card {
  background: var(--card-bg);
  border: 1px solid var(--border-color);
  border-radius: 10px;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.kpi-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
}
.kpi-label {
  font-size: 13.5px;
  color: var(--text-secondary);
}
.pill {
  font-size: 13.5px;
  font-weight: 600;
  padding: 3px 10px;
  border-radius: 999px;
  white-space: nowrap;
}
.kpi-value-row {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}
.kpi-sub-note {
  font-size: 13.5px;
  color: var(--text-secondary);
}
.kpi-value {
  font-size: 28px;
  font-weight: 700;
  color: var(--text-color);
  font-variant-numeric: tabular-nums;
}
.kpi-value.good,
strong.good {
  color: #047857;
}
.kpi-value.warn,
strong.warn {
  color: #b45309;
}
.mv-bv-compare {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 2px 0;
}
.bar-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13.5px;
}
.bar-label {
  width: 74px;
  flex-shrink: 0;
  color: var(--text-secondary);
  text-align: justify;
  text-align-last: justify;
}
.bar-track {
  flex: 1;
  height: 9px;
  background: rgba(148, 163, 184, 0.16);
  border-radius: 999px;
  overflow: hidden;
}
.bar-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.3s ease;
}
.bar-fill.mv {
  background: #3b82f6;
}
.bar-fill.bench {
  background: #f59e0b;
}
.bar-fill.aeq {
  background: #a855f7;
}
.bar-fill.cf-bar {
  background: #94a3b8;
}
.bar-fill.ops-bar {
  background: #f59e0b;
}
.bar-label.attr-label {
  flex: 0 0 112px;
  width: 112px;
  text-align: left;
  text-align-last: left;
}
.attr-bars {
  margin: 6px 0 4px;
  gap: 10px;
}
.attr-summary-line {
  margin-top: auto;
  line-height: 1.5;
}
.bar-fill.bv.good {
  background: #10b981;
}
.bar-fill.bv.warn {
  background: #f59e0b;
}
.bar-num {
  min-width: 78px;
  text-align: right;
  font-size: 14px;
  font-weight: 600;
  color: var(--text-color);
  font-variant-numeric: tabular-nums;
}
.bar-num.good {
  color: #047857;
}
.bar-num.warn {
  color: #b45309;
}
.card1-footer {
  justify-content: space-between;
}
.kpi-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13.5px;
  color: var(--text-secondary);
  align-items: center;
}
.attr-rows {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-top: 2px;
}
.attr-row {
  display: flex;
  align-items: center;
  font-size: 12.5px;
  gap: 6px;
}
.attr-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}
.attr-dot.bv {
  background: #10b981;
}
.attr-dot.pb {
  background: #3b82f6;
}
.attr-dot.cf {
  background: #94a3b8;
}
.attr-name {
  color: var(--text-secondary);
  flex: 1;
}
.attr-val {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.positive {
  color: #dc2626;
}
.negative {
  color: #047857;
}
.pro-panel {
  background: var(--card-bg);
  border: 1px dashed var(--border-color);
  border-radius: 10px;
  padding: 10px 16px;
  margin-bottom: 14px;
}
.pro-panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  cursor: pointer;
}
.pro-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-color);
}
.pro-groups {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid var(--border-color);
}
@media (max-width: 1100px) {
  .pro-groups {
    grid-template-columns: 1fr;
  }
}
.pro-group-card {
  background: rgba(148, 163, 184, 0.06);
  border: 1px solid var(--border-color);
  border-radius: 8px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.pro-group-title {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text-color);
  padding-bottom: 6px;
  border-bottom: 1px dashed var(--border-color);
}
.pro-kv {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}
.pro-k {
  font-size: 13px;
  color: var(--text-secondary);
}
.pro-v {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-color);
  font-variant-numeric: tabular-nums;
  text-align: right;
}
.pro-note {
  font-size: 12px;
  font-weight: 400;
  color: var(--text-secondary);
  margin-left: 4px;
}
.good-text {
  color: #047857;
}
.warn-text {
  color: #b45309;
}
.pro-drags {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.drag-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.drag-chip {
  font-size: 12.5px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 6px;
  background: #fef3c7;
  color: #92400e;
  border: 1px solid rgba(146, 64, 14, 0.18);
  font-variant-numeric: tabular-nums;
}
.chart-card {
  background: var(--card-bg);
  border: 1px solid var(--border-color);
  border-radius: 10px;
  padding: 16px 18px;
  margin-bottom: 14px;
}
.chart-header {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}
.chart-header.clickable {
  cursor: pointer;
}
.chart-title-wrap h3 {
  margin: 0 0 4px;
  font-size: 16px;
  font-weight: 600;
  color: var(--text-color);
}
.chart-hint {
  font-size: 13px;
  color: var(--text-secondary);
}
.wealth-pills {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.w-pill {
  font-size: 13.5px;
  font-weight: 600;
  padding: 4px 11px;
  border-radius: 6px;
  font-variant-numeric: tabular-nums;
}
.w-pill.gray {
  background: rgba(148, 163, 184, 0.16);
  color: #475569;
}
.w-pill.red {
  background: #fee2e2;
  color: #b91c1c;
}
.w-pill.blue {
  background: #dbeafe;
  color: #1d4ed8;
}
.w-pill.green {
  background: #dcfce7;
  color: #065f46;
}
.chart-canvas {
  width: 100%;
}
.main-chart {
  height: 380px;
}
.sub-chart {
  height: 280px;
}
.chart-footnote {
  margin-top: 10px;
  font-size: 12.5px;
  color: #64748b;
  line-height: 1.65;
}
.guide-body {
  display: flex;
  flex-direction: column;
  gap: 18px;
  padding: 4px 2px;
}
.guide-step h4 {
  margin: 0 0 8px;
  font-size: 16px;
  font-weight: 600;
  color: var(--text-color);
}
.guide-step p {
  margin: 0;
  font-size: 15px;
  line-height: 1.8;
  color: var(--text-secondary);
}
.trade-chip {
  display: inline-block;
  margin-right: 6px;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 12px;
}
.trade-chip.sell {
  background: #fee2e2;
  color: #b91c1c;
}
.trade-chip.buy {
  background: #dcfce7;
  color: #065f46;
}
</style>
