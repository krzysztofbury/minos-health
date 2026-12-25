package pl.minoshealth.reference

import java.time.LocalDate

private const val MAX_ASSIGNMENTS = 4096
private const val DEATH = 9

/** How the algorithm's ranks and ward rules left one reported procedure. */
internal class Counted(val code: String, val on: LocalDate?, val use: Use, val rank: Int?)

internal enum class Use { RETAINED, UNRESOLVED, EXCLUDED }

/** The case after the algorithm's preparation: ward exclusions, procedure ranks and length of stay. */
internal data class Facts(
    val principal: String,
    val secondary: List<String>,
    val procedures: List<Counted>,
    val years: Int,
    val days: Int?,
    val dischargeMode: Int?,
) {
    val short: Boolean get() = days != null && days <= 1
}

/** The approved subset of attachment 9 over prepared facts; a port of the site's `grouper/conditions.py`. */
internal class Evaluation(private val rules: GroupRules, private val facts: Facts) {
    private class Answer(val verdict: Verdict, val reason: String, val matched: Set<String> = emptySet())

    class Conditions(val verdict: Verdict, val trace: List<Checked>)

    /** Several roots are alternatives (owner decision 2026-10-07). */
    fun conditions(): Conditions {
        if (rules.roots.isEmpty()) return Conditions(Verdict.UNDETERMINED, emptyList())
        val trace = sortedMapOf<Int, Checked>()
        val verdicts = rules.roots.map { root ->
            val done = HashMap<Int, Answer>()
            answer(root, done, 0).verdict.also { done.forEach { (id, answer) -> trace[id] = checked(id, answer) } }
        }
        return Conditions(either(verdicts), trace.values.toList())
    }

    private fun either(verdicts: List<Verdict>): Verdict = when {
        Verdict.MET in verdicts -> Verdict.MET
        verdicts.all { it == Verdict.NOT_MET } -> Verdict.NOT_MET
        else -> Verdict.UNDETERMINED
    }

    private fun answer(id: Int, done: HashMap<Int, Answer>, depth: Int): Answer {
        done[id]?.let { return it }
        if (depth > 64) throw BundleException("group condition is too deep")
        val node = rules.nodes[id] ?: throw BundleException("group condition is missing")
        val found = if (!node.proposed) {
            Answer(Verdict.UNDETERMINED, "unsupported_extraction")
        } else when (val rule = node.rule) {
            is Rule.All -> all(rule.children, rule.children.map { answer(it, done, depth + 1) })
            is Rule.Any -> {
                when (val verdict = either(rule.children.map { answer(it, done, depth + 1).verdict })) {
                    Verdict.MET -> Answer(verdict, "child_met")
                    Verdict.NOT_MET -> Answer(verdict, "no_child_met")
                    Verdict.UNDETERMINED -> Answer(verdict, "child_undetermined")
                }
            }
            is Rule.Diagnosis -> diagnosis(rule)
            is Rule.Procedure -> procedure(selector(rule.selector))
            is Rule.Count -> count(rule)
            is Rule.Age -> if (rule.inYears) compared(rule.comparison.holds(facts.years, rule.threshold), "age_compared")
            else Answer(Verdict.UNDETERMINED, "age_unit_not_executable")
            is Rule.Duration -> facts.days?.let { days -> compared(rule.bounds.all { it.comparison.holds(days, it.days) }, "duration_compared") }
                ?: Answer(Verdict.UNDETERMINED, "duration_unresolved")
            is Rule.Discharge -> facts.dischargeMode?.let { compared(it in rule.modes, "discharge_mode_compared") }
                ?: Answer(Verdict.UNDETERMINED, "discharge_mode_unknown")
            is Rule.Unread -> Answer(Verdict.UNDETERMINED, "not_executable:${rule.kind}")
        }
        done[id] = found
        return found
    }

    private fun selector(id: Int): Selector = rules.selectors.getValue(id)

    private fun compared(holds: Boolean, reason: String) = Answer(if (holds) Verdict.MET else Verdict.NOT_MET, reason)

    private fun diagnosis(rule: Rule.Diagnosis): Answer {
        val pool = when (rule.role) {
            Role.PRINCIPAL -> listOf(facts.principal)
            Role.SECONDARY -> facts.secondary
            Role.ANY -> facts.secondary + facts.principal
        }
        val selector = selector(rule.selector)
        val matched = pool.filterTo(HashSet(), selector::lists)
        return when {
            matched.isNotEmpty() -> Answer(Verdict.MET, "list_member", matched)
            pool.any(selector::inFamily) -> Answer(Verdict.UNDETERMINED, "unresolved_fact")
            else -> Answer(Verdict.NOT_MET, "no_list_member")
        }
    }

    private fun procedure(selector: Selector): Answer {
        val matched = HashSet<String>()
        var doubt: String? = null
        for (item in facts.procedures) {
            val listed = selector.lists(item.code)
            if ((!listed && !selector.inFamily(item.code)) || item.use == Use.EXCLUDED) continue
            when {
                item.use == Use.UNRESOLVED || !listed -> doubt = doubt ?: "unresolved_fact"
                item.rank == 3 || item.rank == 4 -> matched += item.code
                // Paragraph 77: a minor procedure directs only a stay under 2 days.
                item.rank == 2 && facts.days == null -> doubt = doubt ?: "rank_2_duration_unknown"
                item.rank == 2 && facts.short -> matched += item.code
                item.rank == 1 -> doubt = doubt ?: "rank_1_role_unreviewed"
            }
        }
        return when {
            matched.isNotEmpty() -> Answer(Verdict.MET, "list_member", matched)
            doubt != null -> Answer(Verdict.UNDETERMINED, doubt)
            else -> Answer(Verdict.NOT_MET, "no_list_member")
        }
    }

    private fun firm(selector: Selector): List<Counted> = facts.procedures.filter {
        selector.lists(it.code) && it.use == Use.RETAINED && (it.rank == 3 || it.rank == 4 || (it.rank == 2 && facts.short))
    }

    private fun count(rule: Rule.Count): Answer {
        if (rule.scoped) return Answer(Verdict.UNDETERMINED, "count_scope_unreviewed")
        val selector = selector(rule.selector)
        val firm = firm(selector)
        // Unresolved codes, families, rank 1 and rank 2 of an unknown stay could still count.
        val maybe = facts.procedures.filter {
            it !in firm && it.use != Use.EXCLUDED && (selector.lists(it.code) || selector.inFamily(it.code)) &&
                !(it.rank == 2 && facts.days != null && !facts.short)
        }
        return when {
            matching(firm, rule.repeats) >= rule.required -> Answer(Verdict.MET, "count_reached", firm.mapTo(HashSet(), Counted::code))
            matching(firm + maybe, rule.repeats) >= rule.required -> Answer(Verdict.UNDETERMINED, "count_needs_unresolved")
            else -> Answer(Verdict.NOT_MET, "count_below_required")
        }
    }

    /** Most procedures on different days and, unless repeats count, with different codes (paragraphs 103, 134, 136). */
    private fun matching(items: List<Counted>, repeats: Boolean): Int {
        if (repeats) return items.distinctBy(Counted::on).size
        val days = items.groupBy(Counted::code) { it.on }
        val owner = HashMap<LocalDate?, String>()
        fun place(code: String, tried: HashSet<LocalDate?>): Boolean = days.getValue(code).any { day ->
            tried.add(day) && (day !in owner || place(owner.getValue(day), tried)).also { if (it) owner[day] = code }
        }
        return days.keys.count { place(it, HashSet()) }
    }

    private fun all(ids: List<Int>, answers: List<Answer>): Answer {
        if (answers.any { it.verdict == Verdict.NOT_MET }) return Answer(Verdict.NOT_MET, "child_not_met")
        if (answers.any { it.verdict == Verdict.UNDETERMINED }) return Answer(Verdict.UNDETERMINED, "child_undetermined")
        val children = ids.map { rules.nodes.getValue(it).rule }.zip(answers)
        val nested = nested(ids)
        val procedures = children.filter { it.first is Rule.Procedure || it.first is Rule.Count }.map { it.second.matched }
        val shared = procedures.indices.any { left -> (left + 1..procedures.lastIndex).any { right -> procedures[left].any(procedures[right]::contains) } }
        // A counted procedure must not also meet a sibling requirement; how to share it is unreviewed.
        if (children.any { it.first is Rule.Count } && (nested.any { it is Rule.Procedure || it is Rule.Count } || shared)) return shared()
        distinct(children.filter { it.first is Rule.Diagnosis }.map { it.second.matched }, nested.any { it is Rule.Diagnosis }, false)?.let { return it }
        distinct(children.filter { it.first is Rule.Procedure }.map { it.second.matched }, nested.any { it is Rule.Procedure }, rules.code in DISTINCT_DATE_GROUPS)
            ?.let { return it }
        return Answer(Verdict.MET, "all_children_met")
    }

    private fun shared() = Answer(Verdict.UNDETERMINED, "shared_fact_unreviewed")

    /** Two required facts never share one code (paragraphs 134, 143); null when they need not. */
    private fun distinct(sets: List<Set<String>>, nested: Boolean, byDate: Boolean): Answer? {
        if (sets.isNotEmpty() && nested) return shared()
        if (sets.size < 2) return null
        if (byDate) return Answer(Verdict.UNDETERMINED, "distinct_date_rule_unreviewed")
        if (sets.fold(1L) { size, set -> minOf(size * set.size, MAX_ASSIGNMENTS + 1L) } > MAX_ASSIGNMENTS) {
            return Answer(Verdict.UNDETERMINED, "assignment_unbounded")
        }
        fun assign(at: Int, used: Set<String>): Boolean = at == sets.size || sets[at].any { it !in used && assign(at + 1, used + it) }
        return if (assign(0, emptySet())) null else Answer(Verdict.NOT_MET, "same_fact_counted_twice")
    }

    /** Rules below the expressions among these conditions. */
    private fun nested(ids: List<Int>): Set<Rule> {
        val seen = HashSet<Int>()
        val found = HashSet<Rule>()
        val pending = ids.filterTo(ArrayList()) { children(it) != null }
        while (pending.isNotEmpty()) {
            val id = pending.removeAt(pending.lastIndex)
            if (seen.add(id)) children(id)?.let(pending::addAll) ?: found.add(rules.nodes.getValue(id).rule)
        }
        return found
    }

    private fun children(id: Int): List<Int>? = when (val rule = rules.nodes.getValue(id).rule) {
        is Rule.All -> rule.children
        is Rule.Any -> rule.children
        else -> null
    }

    private fun checked(id: Int, answer: Answer): Checked {
        val node = rules.nodes.getValue(id)
        val rule = node.rule
        val source = when (rule) {
            is Rule.Diagnosis -> selector(rule.selector).source()
            is Rule.Procedure -> selector(rule.selector).source()
            is Rule.Count -> selector(rule.selector).source()
            else -> null
        }
        val observed = if (!node.proposed) null else when (rule) {
            is Rule.Age -> Observed(facts.years)
            is Rule.Duration -> Observed(facts.days)
            is Rule.Discharge -> Observed(facts.dischargeMode)
            is Rule.Count -> if (rule.scoped) null else Observed(matching(firm(selector(rule.selector)), rule.repeats))
            else -> null
        }
        return Checked(id, answer.verdict, answer.reason, rule, answer.matched.sorted(), observed, source)
    }

    /** Paragraphs 105-111: when procedures leave a group without its own (`procedural` false) open. */
    fun routing(procedural: Boolean): Pair<Verdict, String> {
        if (procedural || rules.code in CONSERVATIVE_GROUPS) return Verdict.MET to "routing_not_restricted"
        val used = facts.procedures.filter { it.use != Use.EXCLUDED }
        if (used.any { it.use == Use.UNRESOLVED }) return Verdict.UNDETERMINED to "unresolved_procedure"
        if (used.any { item -> (item.rank ?: 0) > 2 && rules.selectors.values.none { it.lists(item.code) } }) {
            return Verdict.UNDETERMINED to "contract_scope_unknown"
        }
        if (used.any { it.rank == 2 }) {
            if (facts.days == null) return Verdict.UNDETERMINED to "rank_2_duration_unknown"
            if (facts.short) return Verdict.NOT_MET to "minor_procedure_short_stay"
        }
        return Verdict.MET to "conservative_allowed"
    }

    companion object {
        /** Paragraph 134: these may count one code twice on different dates. */
        private val DISTINCT_DATE_GROUPS = setOf("E11", "N24")

        /** Paragraph 111. */
        private val CONSERVATIVE_GROUPS = setOf("N24")

        /** Facts that differ from the reported ones by one plausible documentation error. */
        fun nearby(rule: Rule, facts: Facts): Pair<Fact, List<Facts>>? = when {
            rule is Rule.Age && rule.inYears ->
                Fact.YEARS to listOf(facts.years - 1, facts.years + 1).filter { it in 0..200 }.map { facts.copy(years = it) }
            rule is Rule.Duration && facts.days != null ->
                Fact.DAYS to listOf(facts.days - 1, facts.days + 1).filter { it >= 1 }.map { facts.copy(days = it) }
            // Why: whether a patient died is never offered as a documentation check.
            rule is Rule.Discharge -> Fact.DISCHARGE_MODE to rule.modes.filter { it != DEATH }.map { facts.copy(dischargeMode = it) }
            else -> null
        }
    }
}
