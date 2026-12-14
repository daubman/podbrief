# Right-sizing a segment: worked examples

Hand-authored compressions of the longest segments PodBrief has shipped, for use
as DSPy few-shot material and as the reference for what "right-sized" means.

The rule these encode is **not** a word cap. It is: spend words on what changes
the listener's understanding, and spend none on list, repetition or procedure.
A 200-word paragraph can be entirely sourced and still be wrong.

Every compression below keeps every fact a listener gains from. Nothing is
invented; the shortening comes only from removing the four patterns named at the
end.

---

## 1. Cybersecurity — 203w shipped, 104w compressed (-49%)

**Shipped:**

> Russian national Searzhudin Tamirlanovich Aktulaev appeared in a San Francisco
> federal court on Monday facing a maximum sentence of 20 years in prison for a
> malware campaign that infected the devices of more than 80,000 freelancers.
> According to The Record, Aktulaev was arrested in Cyprus in May 2025 and
> extradited to the United States last week. Prosecutors say that between June
> 2016 and November 2017, Aktulaev used 255 fake user accounts on an online
> messaging platform owned by a freelance employment tech company to spread
> malware via malicious Microsoft Excel attachments. The indictment includes
> charges of conspiracy, aggravated identity theft, and the transmission of code
> to cause damage to a protected computer. Aktulaev utilized variants of malware
> known as TVRAT, TVSPY, or TeamSpy to exploit a vulnerability in the remote
> access tool TeamViewer, as well as DarkVNC to exploit a bug in VNC Viewer,
> allowing him to take over devices to steal data and commit fraud. About half of
> the victims were based in the United States, primarily in California, and
> Aktulaev maintained a document containing stolen personal information and
> e-commerce login credentials for hundreds of victims. He is currently being
> held in federal custody with his next hearing scheduled for October 5.

**Compressed:**

> A Russian national has appeared in a San Francisco federal court facing up to
> twenty years for a malware campaign that infected the devices of more than
> eighty thousand freelancers. According to The Record, prosecutors say
> Searzhudin Aktulaev used two hundred fifty-five fake accounts on a freelance
> employment platform to spread malware through malicious Excel attachments
> between 2016 and 2017, exploiting flaws in the remote access tools TeamViewer
> and VNC Viewer to take over devices and steal data. About half the victims were
> in the United States, mostly in California, and he kept a file of stolen logins
> for hundreds of them. He was extradited from Cyprus last week.

Removed: four malware strain names (a list, not information), the full charge
enumeration, the arrest date, custody status and next hearing date, and the
repeated full formal name.

---

## 2. World news — 193w shipped, 92w compressed (-52%)

**Shipped opens** with Wong's guilty plea and "a maximum life sentence", then
spends its closing sentence restating the exposure as "three to ten years, or up
to life imprisonment if deemed to be of a grave nature" - the same fact twice -
and details the prosecution's evidence (visited countries, met politicians,
posted on social media) that the charge already implies.

**Compressed:**

> Joshua Wong, the twenty-nine-year-old Hong Kong pro-democracy activist, has
> pleaded guilty to conspiring to seek foreign sanctions against Hong Kong and
> China, a national security charge carrying up to life in prison. Prosecutors
> said he worked with exiled activist Nathan Law to urge foreign governments to
> impose sanctions and other hostile measures. Wong has been in continuous
> detention since November 2020 and was due for release in January 2027. He is
> the only activist in Hong Kong prosecuted twice under the security law, having
> been sentenced to four years and eight months in 2024 for conspiracy to commit
> subversion.

---

## 3. US news — 190w shipped, 97w compressed (-49%)

**Shipped** tours every retaliation site: Jordan intercepting ten missiles, Camp
Titin "near the borders of Israel and Saudi Arabia", a base in Erbil, drones in
Kuwait, sirens in Bahrain.

**Compressed:**

> The United States has launched a new wave of airstrikes on the Iranian
> Revolutionary Guard, prompting retaliatory strikes against American interests
> across Bahrain, Kuwait, Jordan and Iraq. U.S. Central Command said the strikes
> answered attempted attacks on American service members and commercial shipping
> in the Strait of Hormuz. The Iranian Red Crescent reported that four people,
> including a child, were killed and more than fifty wounded when a U.S. missile
> struck a home during a wedding in Kuhestak. Oil prices rose after two tankers
> were hit in the strait, which Iran has effectively closed to shipping.

Removed: the site-by-site tour, compressed to "across Bahrain, Kuwait, Jordan and
Iraq" - keeping the one strike with human consequences.

---

## The four patterns

1. **Enumeration** - every base, every strain, every charge. Give the shape plus
   the item that matters.
2. **Restatement** - the same fact in two forms, usually a sentence apart.
3. **Procedural furniture** - hearing dates, custody status, arrest location,
   docket numbers. A listener cannot act on them.
4. **Formal repetition** - full name and title after the first mention.

## Status

The prompt block derived from these (`SPEND WORDS WHERE THEY COUNT`, v7 in the
working tree) is **NOT deployed and NOT measured**. The A/B could not be run:
regenerating these segments needs the article context they were written from,
and those URLs no longer return usable text. Two prompt changes made confidently
without measurement this week both turned out worse, so this one waits for a
measurable test - most likely by capturing article context alongside the segment
at generation time, so an A/B can replay the real input later.
