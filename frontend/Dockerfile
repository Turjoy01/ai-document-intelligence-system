FROM node:22-alpine
WORKDIR /app
RUN addgroup -g 10001 app && adduser -u 10001 -G app -s /bin/sh -D app
USER app
EXPOSE 3000
CMD ["node", "-e", "require('http').createServer((_,res)=>{res.writeHead(200);res.end('DocInt Frontend Placeholder')}).listen(3000)"]
