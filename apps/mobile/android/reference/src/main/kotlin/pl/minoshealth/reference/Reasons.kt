package pl.minoshealth.reference

/** The site's Polish explanations (`cli/grouping_output.py`) for the reasons this engine gives. */
fun explanation(reason: String): String =
    if (reason.startsWith("not_executable:")) "Ten rodzaj warunku nie jest obsługiwany: " + reason.substringAfter(':')
    else REASONS[reason] ?: reason.replace('_', ' ')

const val NEAR_MISS_NOTICE =
    "Sprawdź zgodność podanego faktu z dokumentacją. Zmiana tego faktu mogłaby zmienić kwalifikację według obsługiwanych reguł; " +
        "to nie zalecenie zmiany opieki lub kodowania."

const val DISCLAIMER =
    "Wynik referencyjny według obsługiwanego zakresu reguł, nie decyzja NFZ ani porada medyczna. Wybór grupy należy do świadczeniodawcy. " +
        "Sprawdzaj wyłącznie udokumentowaną opiekę; nie dopisuj rozpoznań ani procedur dla wyższej wyceny."

const val TARIFF_NOTICE =
    "To punkty bazowe, bez modyfikatorów taryfy. Dla tego dnia świadczenia Minos nie ma sprawdzonej tabeli modyfikatorów, " +
        "którą NFZ ogłasza na każdy rok osobno. Wartość rozliczenia może być inna."

const val WARD_NOTICE =
    "W dniu świadczenia katalog nie wymienia przy tej grupie zakresu zgłoszonego oddziału. " +
        "Przed rozliczeniem sprawdź zakresy świadczeń w karcie grupy."

val LIMITATIONS = listOf(
    "Ocena obejmuje zatwierdzony podzbiór reguł. Warunki nieobsługiwane pozostają nierozstrzygnięte.",
    "Grupy bez dopasowania listy kierunkowej nie są oceniane; brak kandydata nie dowodzi wykluczenia.",
    "Wycena stosuje założenia właściciela z 2026-10-07: MODTAR, mnożenie współczynników i zaokrąglenie raz do 0,01 punktu.",
)

private val REASONS = mapOf(
    "list_member" to "Zgłoszony kod spełnia wymaganie listy.",
    "no_list_member" to "Brak zachowanego kodu spełniającego wymaganie listy.",
    "unresolved_fact" to "Niepewny fakt lub nierozwinięta rodzina kodów.",
    "age_compared" to "Porównano ukończone lata w dniu przyjęcia z progiem reguły.",
    "duration_compared" to "Porównano czas pobytu po wyłączeniach z progami reguły.",
    "discharge_mode_compared" to "Porównano zgłoszony tryb wypisu z regułą.",
    "count_reached" to "Osiągnięto wymaganą liczbę procedur według polityki zliczania.",
    "count_below_required" to "Liczba kwalifikowanych procedur jest poniżej wymaganej.",
    "count_needs_unresolved" to "Wymagana liczba zależy od nierozstrzygniętych procedur.",
    "all_children_met" to "Wszystkie wymagane części są spełnione.",
    "child_met" to "Co najmniej jedna alternatywa jest spełniona.",
    "child_not_met" to "Co najmniej jedna wymagana część nie jest spełniona.",
    "no_child_met" to "Żadna alternatywa nie jest spełniona.",
    "child_undetermined" to "Wynik zależy od nierozstrzygniętej części.",
    "same_fact_counted_twice" to "Ten sam kod nie może spełnić obu wymagań.",
    "unsupported_extraction" to "Treść warunku nie ma obsługiwanej interpretacji.",
    "shared_fact_unreviewed" to "Współdzielenie faktów między wymaganiami wymaga interpretacji.",
    "contract_scope_unknown" to "Brak zakresu umowy potrzebnego do oceny ścieżki zachowawczej.",
    "minor_procedure_short_stay" to "Mały zabieg i krótki pobyt wykluczają tę ścieżkę zachowawczą.",
    "conservative_allowed" to "Ścieżka zachowawcza jest dopuszczona.",
    "routing_not_restricted" to "Brak ograniczenia ścieżki dla tej grupy.",
    "not_in_governing_catalog" to "Brak grupy w katalogu obowiązującym w dniu świadczenia.",
    "catalog_rows_ambiguous" to "Więcej niż jeden wiersz katalogu obowiązuje w tym dniu.",
    "roots_as_alternatives" to "Korzenie warunków oceniono jako alternatywy.",
    "no_reference_root" to "Brak korzenia warunków do oceny.",
    "duration_unresolved" to "Czas dla grupowania jest nieznany; sprawdź pobyty i raport produktów.",
    "rank_2_duration_unknown" to "Ranga 2 wymaga znanego czasu pobytu.",
    "rank_1_role_unreviewed" to "Rola procedury rangi 1 w tym wymaganiu jest nierozstrzygnięta.",
    "unresolved_procedure" to "Nierozstrzygnięta procedura uniemożliwia ocenę ścieżki.",
    "age_unit_not_executable" to "Jednostka wieku nie jest obsługiwana.",
    "discharge_mode_unknown" to "Nie podano trybu wypisu.",
    "distinct_date_rule_unreviewed" to "Wyjątek od zliczania kodów na różnych datach nie jest obsługiwany.",
    "assignment_unbounded" to "Przekroczono limit przyporządkowania faktów do wymagań.",
    "count_scope_unreviewed" to "Zakres łącznego zliczania nie jest obsługiwany.",
    "standard_value" to "Standardowa wartość katalogowa dla trybu hospitalizacji.",
    "short_stay_value" to "Wartość katalogowa dla krótkiego pobytu.",
    "short_stay_column_blank" to "Pusta kolumna krótkiego pobytu: użyto wartości standardowej.",
    "governing_catalog_row_not_unique" to "Brak jednoznacznego wiersza katalogu.",
    "mode_value_absent" to "Katalog nie podaje wartości dla tego trybu.",
    "one_day_dates_inconsistent" to "Leczenie jednego dnia wymaga tej samej daty przyjęcia i wypisu.",
    "one_day_treatment" to "Wartość katalogowa leczenia jednego dnia.",
    "ward_duration_not_positive" to "Czas po wyłączeniach nie jest dodatni.",
    "day_stay_hours_unknown" to "Katalog 1ae wymaga czasu w godzinach, którego nie zgłoszono.",
)
