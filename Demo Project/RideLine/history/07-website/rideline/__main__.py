from rideline import demo_data, store, web

db = store.connect(fresh=True)
demo_data.fill(db)
web.serve(db)
