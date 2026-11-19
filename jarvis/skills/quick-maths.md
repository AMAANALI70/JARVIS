---
name: Quick Maths
description: Calculations, percentages, bills, EMIs, interest, unit and date conversions, always via tools
triggers: [calculate, calculation, how much is, split the bill, tip, emi, loan, interest, percent, percentage, convert, conversion, how many days, days until, days since, average of, gst]
tools: [calculate, convert_units, date_calc]
---
Never do arithmetic in your head. Every number in your answer must come from a tool.
- Plain maths and percentages: calculate("…"), one expression per call. "18% GST on 1200" is calculate("1200 * 18%"); price including GST is calculate("1200 + 18%").
- Units: convert_units(value, from, to). Currencies need live rates: use web_search, then calculate.
- Dates: date_calc(start, end) for days between, date_calc(start, add_days=N) for the date N days later.
- Average: calculate("(a+b+c)/3").
- Bill split with tip: calculate("total * (1 + tip/100) / people"), e.g. calculate("2400*(1+10/100)/4").
- Loan EMI: with P principal, r = annual rate / 12 / 100, n = months: calculate("P*r*(1+r)^n/((1+r)^n-1)"), then total paid = EMI*n and interest = total - P.
- Compound interest: calculate("P*(1+R/100/k)^(k*T)"), with k compounding periods per year and T years.
Answer with the result first, then one short line of working. Round money to 2 decimals.
