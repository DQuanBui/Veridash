# Changelog

Notable changes to Veridash. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
versions follow [Semantic Versioning](https://semver.org/).

## [1.9.0] - 2026-12-07

### Added
- **Year over year.** With monthly or quarterly data that goes back far enough, the trend chart and
  the insights compare the last complete period with the same month or quarter a year earlier,
  which is the fair comparison when a metric is seasonal. The benchmark recomputes it with pandas.
- **The health check spots one label spelled two ways.** North and north, or New York with one space
  and with two, are the same group but were counted as two, splitting its total across two bars with
  no warning. Category columns with such labels are now listed with the spellings found, explained,
  given a fix and counted in the score (3 points per column, up to 12).

### Changed
- **The pictures show the app as it is.** The tour on the Home page is retaken from the current
  screens in light and dark mode: it showed five health checks and a chart the retail example no
  longer produces, and in dark mode the Check any text picture was cut off halfway. Most of the
  README screenshots dated from before the redesign; all ten and the demo are retaken.

### Fixed
- **Downloads keep the file's real name.** Accented and non-Latin letters in a file name were
  replaced by underscores, so "doanh thu tháng 3.csv" exported as "doanh_thu_th_ng_3". They are now
  kept, every download is named the same way, and each answer on Ask your data is named after its
  question instead of all being "veridash_answer.csv".
- **An empty column is reported, not just dropped.** A named column with no values at all used to
  disappear from the analysis without a word. A note under the file name now says which columns
  were left out.
- **Compare says how each file was read, and which one failed.** A skipped title, a Total row left
  out or the sheet that was opened is now noted under the file names, since a difference in how two
  files were read could pass for a difference in the data. When a file cannot be read, the message
  names it instead of saying "one of the files".
- **Euros, pounds and yen are shown as written.** Amounts such as € 1.250,00 were read correctly but
  then printed with a dollar sign in every KPI, chart axis, insight and export. The symbol in the
  file is now kept, and when a file is clearly in one currency its other money columns use it too.
- **Column names are read as words, not letters.** Deciding whether a metric is summed or averaged,
  and whether it is money, looked for hints anywhere inside the name. So page_views, mileage and
  usage were averaged because they contain "age", net_revenue_after_discounts was averaged because
  of "discount", and feedback_score was shown in dollars because of "fee". Hints now have to be
  whole words, and a word for something that adds up (amount, total, revenue) wins over one for a
  level (price, discount).
- **Long names stay on the screen.** On a phone, a long file name ran past the right edge and was cut
  off, and the example questions on Ask your data did the same when column names were long. Both now
  wrap.
- **The column profile fits a phone.** On the Data tab it was a six-column table almost twice as wide
  as the screen, with the summary and notes out of sight behind a sideways scroll. On phones each
  column of the file is now its own block: name and type, completeness, distinct values, summary and
  notes. On any screen the table can be reached and scrolled with the keyboard.
- **Headings follow a proper outline.** Card headings on Home, the Guide, the Benchmark page and the
  Ask your data tab jumped from level 2 straight to level 4, which breaks heading navigation in a
  screen reader. They are now level 3, and the corner cell of the Home comparison table has a name.
- **Faint text is readable.** An accessibility audit found two places below the WCAG AA contrast
  minimum: the step numbers on the Guide (1.5:1) and the How to fix link under each data issue
  (3.7:1). Both now use text colors that pass in light and dark mode.

## [1.8.0] - 2026-12-06

### Added
- **A typical year, or a typical week.** For totals and counts with a date column, a new chart shows the
  average of each calendar month once the file covers every month at least twice, or of each weekday
  once it covers four weeks, with a dotted line for the overall average. A month that is still running
  is left out, the insights name the strongest and weakest, and with only two years the chart says the
  pattern is a hint, not a rule. The benchmark recomputes these figures with pandas as well.
- **See the outliers, not just how many.** When the main metric has values outside the usual range, a
  new quick question under Ask your data lists those records, furthest out first, using the same rule
  as the health check (1.5 x IQR), so the list matches the count. The health check's advice points to it.
- **AI insights that fail the fact-check are sent back once.** When Gemini's draft contains numbers
  that do not match the data, it is returned with the checker's verdict on each one and asked to
  correct or drop them. The rewrite is used only if it has fewer unverified numbers, and a note says
  what happened. This uses one more AI call, and only when a draft fails.
- **Reports with a title above the table load as they are.** A title, a date line or blank rows above
  the header row are skipped in CSV and Excel files, and a note says which row the column names came
  from. Before, the title became the only column name, or the file was rejected for having uneven rows.

### Changed
- **Screen readers can move between sections.** With a file open, the Analyze page offered no headings
  at all, because every card title was a styled paragraph. The file name is now announced as the page
  heading and each card title as a heading below it, on every page, with no change to how they look.
- **Large files load about three times faster.** Working out what each column holds took most of the
  time: on a 300,000-row file, loading fell from 7.7 to 2.6 seconds. The checks now run on whole columns
  at once, and a column of names or notes is recognised from a sample instead of being cleaned cell by
  cell. Every column is typed and read exactly as before.
- **A busy or unreachable Gemini costs nothing and says what to do.** When the rate limit is hit, the
  message gives the wait Gemini asked for ("Try again in about 30 seconds") or says the daily quota is
  used up, instead of pausing the page for retries that could not work. A request that never got an
  answer no longer uses up one of the session's AI calls, and the Insights tab says the AI insights did
  not come through and offers Try again, with the rule-based insights shown in the meantime.

### Security
- **The Excel report never turns text from your file into a formula or a link.** A cell that starts
  with "=" was written as a live formula, so a value such as `=cmd|' /C calc'!A0` in an uploaded file
  would have run when the report was opened, and ordinary text such as "=> see note" made Excel report
  the file as damaged. Every value is now written as plain text.

### Fixed
- **Ask your data no longer draws a line through unrelated records.** An answer made of whole rows that
  happen to start with a date, such as the largest orders, got a zig-zag line joining them in table
  order. A line is now drawn only for a real series: one row per date, in date order.
- **Numbers read cleanly at the edges.** A value just under a million showed as "$1,000.0K" and is now
  "$1.00M"; a value that rounds to zero no longer carries a minus sign, so a correlation of -0.004 reads
  0.00 in the text and in the heatmap instead of -0.00, and a change of 0.0% has no plus or minus.
- **The Excel report downloads for files with quoted column names.** A column called 'quoted' gave a
  chart sheet a name ending in an apostrophe, which Excel does not allow, and the whole download failed.
- **On phones, the notes under a chart wrap inside the card.** A long note, such as the one explaining
  the edge bins of a distribution, ran past the card's edge and was cut off mid-sentence.
- **A workbook opens on the sheet that holds the table.** An empty Sheet1 or a cover page in front of
  the data used to stop the file with "no data rows", and the sheet menu was out of reach. Veridash now
  opens the first sheet with a table and says so, and if a chosen sheet is empty the message names it
  and offers the other sheets.
- **A year, postcode or order number is never chosen as the main metric.** A file whose first number
  column was a year opened on "Total year: 80,860". Numbers that label a row instead of measuring
  something are now passed over and kept out of the correlation charts. If a file has no other numbers,
  its records are counted, and the column can still be picked by hand in the sidebar.
- **A closing Total row is no longer counted twice.** An export that ends with a row labelled Total or
  Grand total doubled every sum and added "Total" as a group of its own. The row is left out when it is
  the last one and really is the sum of the rows above, and a note says so.
- **A number or date column stays one when its gaps are typed in.** With more than one cell in ten
  holding "-", "N/A", "TBD" or an Excel error such as #DIV/0!, the whole column used to be treated as
  text and dropped out of the metrics and charts. Those cells are still counted and reported as values
  that could not be read.
- **Files that are not saved as UTF-8 read correctly.** A plain CSV from Excel on Windows keeps its curly
  quotes, dashes and euro signs (they became invisible control characters), and Excel's Unicode Text
  (UTF-16) opens instead of loading as one garbled column. A UTF-8 file with a byte-order mark no longer
  shows a technical note.
- **Numbers written with a decimal comma** (12,5 or 1.234,56, common in European exports) are read as
  12.5 and 1234.56. They used to lose the comma and come out ten to a thousand times too large. The
  column is judged as a whole, so 1,234 in an English-style file is still one thousand two hundred, and
  a note under the file name says which columns were read this way.
- **Day-first dates are read the same way in every row.** In a column written as 13/06/2024, the value
  05/06/2024 was read as 6 May while its neighbours were read as June, which scrambled trends without
  any warning. The column now decides, and a note says when dates were read day first.

## [1.7.0] - 2026-11-14

### Added
- **A browser tab title for each page,** such as Analyze · Veridash.
- **Headline numbers that show direction:** changes are green with an up arrow or red with a down arrow (and say
  so to screen readers), and the main total on Analyze carries a small trend line.
- **Completeness bars** in the column profile: teal when full, amber when a little is missing, red at 5% or more.
- **Topic icons** beside each line of the Compare summary.
- **Try a comparison** on the Examples page, with both compare examples as cards.
- **Copy as plain text** on the Insights tab, ready to paste into an email or document.
- **Ask your data:** an Answers heading with a count, a Clear answers button and a CSV download for each answer.

### Fixed
- On phones the analysis tabs wrap onto a second line instead of being hidden behind a scroll arrow (the
  one-line fit broke at 360px and once the web font loaded).
- On phones, headline cards no longer run into the row below.

## [1.6.0] - 2026-11-12

### Added
- **A deep navy hero band** on Home with a faint ledger grid and soft teal and indigo glows; the checked
  worksheet sits on it like a sheet of paper.
- **A matching navy footer band**, so every page closes the way Home opens.
- **Page titles with an icon tile** and a patch of the ledger grid fading out behind them.
- **A cool page background with depth:** an off-white (deep navy in dark mode) with two soft glows, white cards
  with a longer shadow, and a frosted top bar.

### Changed
- Primary buttons have a gentle teal gradient and a defined edge; secondary buttons turn teal on hover.
- Use-case icons are gradient tiles, and the Tested, not just promised note sits on a soft teal to indigo wash.
- Trend charts fill with a tint that fades toward the axis and mark the latest value.
- The downloadable web report opens on the same navy band and uses the site's colors.

### Fixed
- Tab styling had silently stopped applying after a Streamlit update; it is restored, and on phones all six
  analysis tabs now fit on one line instead of Data and Export being cut off.
- Headline numbers on phones sit two per row instead of one per screen.
- The health checks table hid its Penalty column behind a sideways scroll; it now wraps to fit, and in very
  narrow cards the Weight column steps aside.
- An empty strip under framed tables (the Home comparison and the health table) is gone.
- The Home headline stays on two lines at every desktop width.

## [1.5.0] - 2026-11-11

### Added
- **Icons** in the site menu and on every Analyze tab.
- **The worksheet draws itself:** on the Home page each tick draws in, the red circle lands and the margin
  note fades in, once, after the sentence appears or is edited.
- **Pick up where you left off:** Home offers to continue an open file or comparison.
- **A new Analyze start screen:** an upload card that says what you get, beside the three examples, each with
  a small trend line from its data. The Examples page cards gain the same icons and trend lines.
- **Confirmations:** short toasts when an example opens, a file loads, a comparison starts or a file is
  cleared.
- **A start-here guide** at the top of the Overview tab, dismissible with one click.
- **Reset to automatic** in the sidebar once a setting has been changed.
- **A fuller footer** with links to every page, which keep an open file.
- **Guide search and jump links:** filter the common questions as you type, or jump to a section.
- **An illustrated Compare start screen** that shows what a comparison reveals.
- **Download the data behind any chart** from its How this was calculated section.
- **Benchmark in plain words:** an In short summary above the scores, and bars that grow in once.

### Changed
- Switching features in the Home tour fades the new screen in, and buttons press in slightly.
- Load errors offer three ways forward (another file, an example, the file tips), and the encoding,
  uneven-row and sheet errors name the fix. The Loaded toast only appears once a file has loaded.
- All motion is off for visitors who prefer reduced motion.

## [1.4.0] - 2026-11-11

### Added
- **A live fact-check on the Home page:** a sentence about the retail example, marked up like a checked report:
  a green tick on each verified number, a red-pen circle around a wrong one and the reason in the margin.
  Visitors can edit the sentence and watch it re-check.
- **A tour of real screens:** switch between the health check, charts, insights, the text checker, Compare and
  exports, each with a real screen (matching light or dark mode) and a button that opens it with an example.
- **A four-step timeline** for How it works, and a short Tested, not just promised note linking to the
  benchmark.

### Changed
- New type: Bricolage Grotesque for headings and IBM Plex Sans for text, with deep navy ink and calmer,
  sentence-case labels instead of all-caps tags.
- Fewer decorative numbers: the Home stats band and live preview are gone, and example cards show the file
  type and health grade.
- Every page proofread: proper plurals instead of "(s)", clearer messages, and plainer captions.
- On phones, the comparison table stacks into readable rows.

### Fixed
- After a deploy, the live app could keep old copies of its modules and crash (the Compare page failed with an
  ImportError) or show old styles. The app now reloads changed modules and clears cached results by itself.
- The footer year no longer appears on the live site.

## [1.3.0] - 2026-11-11

### Added
- **Compare two files:** a new page that lines up a before and an after file, such as two monthly exports. It
  shows the change in rows, columns, data health and the main metric, a diverging chart and a table of the
  groups that moved it most, and, with a shared ID column, the records that are new, gone or changed. Each
  figure is one SQL query on the two files stacked together.
- **Fact-checked comparison summary:** plain-English sentences built from a fact pack, so every number in them
  passes the fact-check. Changes that round to zero are worded plainly.
- **Comparison download:** a CSV with every compared figure, its before, after and change, and its SQL.
- **Compare examples:** retail 2023 vs 2024 and the portfolio in November vs December 2024, one click each.
- **Check someone else's numbers:** paste any text on the Insights tab and every number in it is checked
  against the file, with a short status and the full reason for any that fail.
- **Benchmark:** the pandas cross-check also recomputes both Compare examples (258 of 258 numbers agree).

### Changed
- Home shows a Compare button, a comparison-table row for a new month's file and updated use cases.
- The Guide explains comparisons and the text checker; the README demo GIF includes both.

## [1.2.0] - 2026-11-11

### Added
- **Trust benchmark:** a deterministic benchmark that plants 1,004 wrong numbers in sentences built from the
  example datasets, sends 38 harmful and 25 harmless queries through the query guard and the sandbox, and
  recomputes 214 headline numbers with pandas. Results are published in `bench/results.json` and checked in CI.
- **Benchmark page:** the scores by error type and attack type, false alarms, safe queries that still run, and
  the story of the two blind spots the first run found. The Home page shows the headline scores.
- **Shareable web report:** one HTML file with no JavaScript that opens in any browser, offline. Verified
  numbers in the insights link to the fact and SQL behind them.
- **Demo GIF** at the top of the README.

### Changed
- **Stricter fact-check:** an explicit sign or a direction word ("rose", "fell by") must match the fact, and a
  group's number must belong to the group named next to it. Planted errors caught rose from 77.9% to 96.0%,
  with no false alarms.
- Unverified numbers now explain why they failed, for example "Wrong group: $209.1K is the figure for
  Apparel, not Electronics".
- The Guide answers how the fact-check is measured and how to share results.

### Removed
- The year next to the author credit in the footer.

## [1.1.0] - 2026-11-10

### Added
- **What drove the latest change:** for totals and counts, a chart shows how much each group added or removed
  between the last two complete periods. The bars add up to the total change, decreases are shown in red, and
  every number is fact-checked.
- **Quick questions:** up to five one-click questions on the Ask tab, answered with ready-made SQL and no
  AI key.
- **Audit trail export:** a CSV of every computed number with its fact ID, whether the insights cite it, and
  the exact SQL behind it.
- **How to fix:** each data-health issue has a practical next step with Excel and Power Query pointers. It
  appears on the Overview tab and in the Excel and PDF reports.
- **Insights in eight languages:** AI insights can be written in English, Spanish, French, German,
  Portuguese, Italian, Dutch or Vietnamese, and the fact-check keeps working.
- **Data tab downloads:** the cleaned data (or only the rows matching a search) and a data dictionary.
- **Example files:** each example can be previewed and downloaded so its layout can be reused.
- **Accessibility:** visible keyboard focus, support for reduced motion, a text alternative for the health
  score, and screen-reader text for unverified numbers.
- **Project tooling:** GitHub Actions CI (Ruff and pytest), Dependabot and optional pre-commit hooks.

### Changed
- The Export tab shows four cards in a two-by-two grid.
- The Home use cases mention the change breakdown, the fix tips and the audit trail.

## [1.0.0] - 2026-11-09

### Added
- Upload a CSV or Excel file, or pick an example: retail sales, HR workforce or investment portfolio.
- A data health score with weighted, capped checks and plain-English issues.
- Recommended charts and KPIs, each showing the DuckDB SQL that produced it.
- Rule-based insights, plus optional Gemini insights with a number-by-number fact-check.
- Ask your data: plain-English questions turned into validated, sandboxed SQL, plus a SQL box.
- Exports: an Excel report with native charts, a PDF summary and a Power BI Starter Kit.
- Light and dark themes, a Home page with use cases and a comparison, a Guide and an Examples page.

[1.7.0]: https://github.com/DQuanBui/Veridash/compare/616c4b5...main
[1.6.0]: https://github.com/DQuanBui/Veridash/compare/9511c51...616c4b5
[1.5.0]: https://github.com/DQuanBui/Veridash/compare/12f3c7b...9511c51
[1.4.0]: https://github.com/DQuanBui/Veridash/compare/5460983...12f3c7b
[1.3.0]: https://github.com/DQuanBui/Veridash/compare/568aefc...5460983
[1.2.0]: https://github.com/DQuanBui/Veridash/compare/d7600e3...568aefc
[1.1.0]: https://github.com/DQuanBui/Veridash/compare/6e9501d...d7600e3
[1.0.0]: https://github.com/DQuanBui/Veridash/commit/6e9501d
