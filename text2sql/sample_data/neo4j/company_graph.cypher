// AskData sample graph: a small company (people, departments, projects, clients) - all invented.
// Run this once in Neo4j Browser or Neo4j Desktop's query tool, on an EMPTY database you use for trying things out.
// It only creates the sample; AskData itself never writes to your graph.

CREATE (eng:Department {name:'Engineering', city:'Pune',   budget:5200000})
CREATE (sal:Department {name:'Sales',       city:'Mumbai', budget:3100000})
CREATE (ops:Department {name:'Operations',  city:'Chennai',budget:2400000})

CREATE (asha:Person   {name:'Asha Rao',     title:'VP Engineering', born:1979, email:'asha@example.com',   salary:310000})
CREATE (vikram:Person {name:'Vikram Shah',  title:'Engineering Manager', born:1984, email:'vikram@example.com', salary:210000})
CREATE (meera:Person  {name:'Meera Iyer',   title:'Senior Engineer', born:1990, email:'meera@example.com',  salary:165000})
CREATE (karan:Person  {name:'Karan Mehta',  title:'Engineer',       born:1995, email:'karan@example.com',  salary:110000})
CREATE (divya:Person  {name:'Divya Nair',   title:'Engineer',       born:1997, email:'divya@example.com',  salary:98000})
CREATE (rohit:Person  {name:'Rohit Verma',  title:'VP Sales',       born:1977, email:'rohit@example.com',  salary:300000})
CREATE (sana:Person   {name:'Sana Qureshi', title:'Account Executive', born:1988, email:'sana@example.com', salary:150000})
CREATE (arjun:Person  {name:'Arjun Das',    title:'Account Executive', born:1992, email:'arjun@example.com', salary:140000})
CREATE (leela:Person  {name:'Leela Pillai', title:'Head of Operations', born:1981, email:'leela@example.com', salary:240000})
CREATE (imran:Person  {name:'Imran Khan',   title:'Operations Analyst', born:1994, email:'imran@example.com', salary:90000})

CREATE (p1:Project {name:'Atlas Platform', status:'active',    budget:1800000, started:date('2025-04-01')})
CREATE (p2:Project {name:'Beacon Mobile',  status:'active',    budget:900000,  started:date('2025-08-15')})
CREATE (p3:Project {name:'Cobalt Reports', status:'completed', budget:450000,  started:date('2024-11-01')})
CREATE (p4:Project {name:'Delta Logistics',status:'planned',   budget:1200000, started:date('2026-02-01')})

CREATE (c1:Client {name:'Northwind Traders', country:'India',     tier:'Gold'})
CREATE (c2:Client {name:'Contoso Retail',    country:'Singapore', tier:'Gold'})
CREATE (c3:Client {name:'Fabrikam Foods',    country:'India',     tier:'Silver'})
CREATE (c4:Client {name:'Tailspin Air',      country:'UAE',       tier:'Silver'})

CREATE (asha)-[:WORKS_IN {since:2016, role:'Head'}]->(eng)
CREATE (vikram)-[:WORKS_IN {since:2018, role:'Manager'}]->(eng)
CREATE (meera)-[:WORKS_IN {since:2019, role:'Member'}]->(eng)
CREATE (karan)-[:WORKS_IN {since:2022, role:'Member'}]->(eng)
CREATE (divya)-[:WORKS_IN {since:2023, role:'Member'}]->(eng)
CREATE (rohit)-[:WORKS_IN {since:2015, role:'Head'}]->(sal)
CREATE (sana)-[:WORKS_IN {since:2020, role:'Member'}]->(sal)
CREATE (arjun)-[:WORKS_IN {since:2021, role:'Member'}]->(sal)
CREATE (leela)-[:WORKS_IN {since:2017, role:'Head'}]->(ops)
CREATE (imran)-[:WORKS_IN {since:2022, role:'Member'}]->(ops)

CREATE (vikram)-[:REPORTS_TO]->(asha)
CREATE (meera)-[:REPORTS_TO]->(vikram)
CREATE (karan)-[:REPORTS_TO]->(vikram)
CREATE (divya)-[:REPORTS_TO]->(meera)
CREATE (sana)-[:REPORTS_TO]->(rohit)
CREATE (arjun)-[:REPORTS_TO]->(rohit)
CREATE (imran)-[:REPORTS_TO]->(leela)

CREATE (meera)-[:ASSIGNED_TO {hours_per_week:20, role:'Tech lead'}]->(p1)
CREATE (karan)-[:ASSIGNED_TO {hours_per_week:35, role:'Developer'}]->(p1)
CREATE (divya)-[:ASSIGNED_TO {hours_per_week:30, role:'Developer'}]->(p2)
CREATE (vikram)-[:ASSIGNED_TO {hours_per_week:10, role:'Sponsor'}]->(p2)
CREATE (meera)-[:ASSIGNED_TO {hours_per_week:10, role:'Reviewer'}]->(p3)
CREATE (imran)-[:ASSIGNED_TO {hours_per_week:25, role:'Analyst'}]->(p4)
CREATE (leela)-[:ASSIGNED_TO {hours_per_week:8,  role:'Sponsor'}]->(p4)

CREATE (p1)-[:FOR_CLIENT {contract_value:2400000, signed:date('2025-03-10')}]->(c1)
CREATE (p2)-[:FOR_CLIENT {contract_value:1100000, signed:date('2025-07-20')}]->(c2)
CREATE (p3)-[:FOR_CLIENT {contract_value:520000,  signed:date('2024-10-05')}]->(c3)
CREATE (p4)-[:FOR_CLIENT {contract_value:1600000, signed:date('2026-01-12')}]->(c4)

CREATE (sana)-[:MANAGES_ACCOUNT {since:2023}]->(c1)
CREATE (sana)-[:MANAGES_ACCOUNT {since:2024}]->(c2)
CREATE (arjun)-[:MANAGES_ACCOUNT {since:2022}]->(c3)
CREATE (arjun)-[:MANAGES_ACCOUNT {since:2025}]->(c4)
CREATE (meera)-[:MENTORS {since:2024}]->(divya)
CREATE (vikram)-[:MENTORS {since:2023}]->(karan);
